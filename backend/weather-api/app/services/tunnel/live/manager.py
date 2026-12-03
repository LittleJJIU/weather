"""Shared persistent source ownership and a completely independent inference loop."""
from datetime import datetime
from hashlib import sha256
import logging
import threading
import time
from uuid import uuid4
import cv2
from app.core.database import SessionLocal
from app.models.tunnel_monitoring import TunnelAlert, TunnelCamera
from app.services.tunnel.service import service, ProcessingBusy
from .alerts import create_alert
from .evidence import EvidenceWriter
from .scheduler import TunnelScheduler
from .resources import TunnelResources
from .storage import existing_file
from .worker import CameraWorker, jpeg

logger=logging.getLogger(__name__)


class TunnelManager:
    def __init__(self, sessions=SessionLocal, processor=service, scheduler=None):
        self.sessions=sessions;self.processor=processor;self.scheduler=scheduler or TunnelScheduler()
        self.lock=threading.RLock();self.workers={};self.stop_event=threading.Event();self.thread=None
        self.evidence=EvidenceWriter(sessions);self.last_evidence=0.
        self.resources=TunnelResources()

    def start(self):
        if self.thread and self.thread.is_alive():return
        self.stop_event.clear()
        with self.sessions() as db:
            for row in db.query(TunnelCamera).filter(~TunnelCamera.source_kind.in_(['rtsp','upload'])):
                row.running=False
            for row in db.query(TunnelAlert).filter(TunnelAlert.evidence_status.in_(['waiting','recording'])):
                row.evidence_status='failed';row.evidence_note='服务重启中断了证据录制'
            db.commit();identities=[r.id for r in db.query(TunnelCamera).filter(TunnelCamera.running==True,TunnelCamera.source_kind.in_(['rtsp','upload']))]
        for identity in identities:
            try:self.activate(identity)
            except Exception:logger.warning('Tunnel source could not resume (%s)',identity)
        self.thread=threading.Thread(target=self.loop,name='tunnel-scheduler',daemon=True);self.thread.start()

    def resolve(self, db, row):
        if row.source_kind=='upload':return str(existing_file(row.source_ref))
        if row.source_kind=='rtsp':return row.source_ref
        raise ValueError('unsupported tunnel source')

    def activate(self, identity):
        with self.lock:
            existing=self.workers.get(identity)
            if existing and existing.thread and existing.thread.is_alive():return
            with self.sessions() as db:
                row=db.query(TunnelCamera).filter_by(id=identity).first()
                if row is None:return
                source=self.resolve(db,row)
                worker=CameraWorker(row,source,self.ended)
                if source.lower().startswith(('rtsp://','rtsps://')):worker.is_file=False
                self.workers[identity]=worker
            worker.start();self.scheduler.last_plan=0

    def update(self, identity):
        with self.lock:worker=self.workers.get(identity)
        if worker:
            with self.sessions() as db:
                row=db.query(TunnelCamera).filter_by(id=identity).first()
                if row:worker.reconfigure(row)
            self.scheduler.last_plan=0

    def stop_source(self, identity):
        with self.lock:worker=self.workers.get(identity)
        if worker:worker.stop()
        self.scheduler.last_plan=0

    def ended(self, worker):
        if self.stop_event.is_set():return
        with self.lock:
            if self.workers.get(worker.identity) is not worker:return
        with self.sessions() as db:
            row=db.query(TunnelCamera).filter_by(id=worker.identity).first()
            if row and (worker.is_file or worker.stop_event.is_set()):row.running=False;db.commit()

    def loop(self):
        while not self.stop_event.is_set():
            try:
                with self.lock:workers=list(self.workers.values())
                allocation=self.scheduler.plan(workers)
                now=time.monotonic()
                due=[w for w in workers if w.online and w.processing and w.identity in allocation
                    and now>=getattr(w,'retry_at',0)
                    and now-w.last_dispatched>=1/max(.000001,allocation[w.identity]) and w.sequence!=w.processed_sequence]
                if due:self.process(min(due,key=lambda w:w.last_dispatched+1/max(.000001,allocation[w.identity])),allocation)
                if now-self.last_evidence>=.5:self.collect_evidence(workers);self.last_evidence=now
            except Exception as exc:
                logger.error('Tunnel background task failed (%s)',type(exc).__name__)
                self.stop_event.wait(.5)
            self.stop_event.wait(.01)

    def process(self, worker, allocation):
        sample=worker.sample()
        if sample is None:return
        original,captured,source_time,sequence,generation,config,engine=sample
        h,w=original.shape[:2];scale=min(1,config.maxEdge/max(h,w))
        frame=original if scale==1 else cv2.resize(original,(round(w*scale),round(h*scale)))
        started=time.monotonic()
        previous_dispatch=worker.last_dispatched
        worker.last_dispatched=started
        worker.inflight=True
        measured=False
        try:
            result=self.processor.process(jpeg(frame),config.variant,sequence,source_time,config.detect,config.confidence,config.enhance,wait_seconds=.25)
            measured=True
            elapsed=(time.monotonic()-started)*1000
            first_file_frame=worker.is_file and worker.processed_sequence==0
            if not first_file_frame and time.monotonic()-captured>max(3,3/max(.000001,allocation[worker.identity])):
                worker.last_processed=time.monotonic();return
            if not worker.accept(result,captured,sequence,generation):return
            if not config.detect:return
            gap=min(3,max(1,3/max(1,allocation[worker.identity])))
            people=engine.track(result['detections'],frame.shape,captured,gap)
            events=engine.evaluate(people,result['detections'],frame.shape[1],frame.shape[0],captured,config,gap)
            for event in events:
                with self.sessions() as db:
                    row=create_alert(db,fingerprint=sha256(f'{worker.identity}:{uuid4().hex}'.encode()).hexdigest(),
                        kind=event['kind'],title=event['title'],source_id=worker.identity,source_name=worker.name,
                        section_id=worker.section_id,details={**event,'source_time':source_time,
                        'frame_id':sequence,'frame_size':[frame.shape[1],frame.shape[0]],
                        'model':'YOLO26s','detection_input':'original','configuration':config.dict()})
                    db.commit()
                    if row:
                        with worker.lock:worker.pending[row.id]=captured
        except ProcessingBusy:
            worker.last_dispatched=previous_dispatch
            return
        except Exception as exc:
            worker.error='处理失败，正在重试';worker.last_processed=time.monotonic()
            worker.retry_at=time.monotonic()+2
            logger.warning('Tunnel inference failed (%s)',type(exc).__name__)
        finally:
            if measured:self.scheduler.observe(worker.identity,(time.monotonic()-started)*1000)
            worker.inflight=False

    def collect_evidence(self, workers):
        with self.sessions() as db:
            waiting=db.query(TunnelAlert).filter_by(evidence_status='waiting').order_by(TunnelAlert.occurred_at).limit(30).all()
            by_id={w.identity:w for w in workers}
            for alert in waiting:
                worker=by_id.get(alert.source_id)
                if worker is None:
                    alert.evidence_status='unavailable';alert.evidence_note='触发时没有可用的视频画面';continue
                with worker.lock:
                    delay=max(0,(datetime.utcnow()-alert.occurred_at).total_seconds()) if alert.kind=='environment' else 0
                    trigger=worker.pending.setdefault(alert.id,time.monotonic()-delay)
                    boundaries=list(worker.segments)
                    segment_start=max((t for t in boundaries if t<=trigger),default=float('-inf'))
                    segment_end=min((t for t in boundaries if t>trigger),default=float('inf'))
                    if worker.buffer and (worker.buffer[-1][0]>=trigger+5 or segment_end<float('inf') or not worker.online):
                        frames=[f for f in worker.buffer if max(trigger-5,segment_start)<=f[0]<=trigger+5 and f[0]<segment_end]
                        alert.evidence_status='recording';db.commit()
                        note='' if frames and frames[0][0]<=trigger-4.8 and frames[-1][0]>=trigger+4.8 else '视频源起止或缓冲限制导致片段不足前后各5秒'
                        if worker.is_file and (segment_start>trigger-5 or segment_end<trigger+5):
                            note=(note+'；' if note else '')+'循环边界处截取同一轮视频，未拼接首尾画面'
                        if any(b[0]-a[0]>.5 for a,b in zip(frames,frames[1:])):note=(note+'；' if note else '')+'录像包含视频源断流时段'
                        self.evidence.submit(alert.id,frames,note,trigger);worker.pending.pop(alert.id,None)
                    elif not worker.online:
                        alert.evidence_status='unavailable';alert.evidence_note='没有可用于录制的画面'
            db.commit()

    def snapshot(self):
        with self.lock:workers=list(self.workers.values())
        allocation=self.scheduler.plan(workers)
        return {'policy':self.scheduler.policy.dict(),'scope':'tunnel','resources':self.resources.snapshot(),'cameras':{
            w.identity:{'status':w.status,'online':w.online,'error':w.error,'allocated_fps':allocation.get(w.identity,0),
            'actual_fps':round(w.actual_fps,1) if w.online else 0,'processing_ms':round(self.scheduler.costs.get(w.identity,0),1),
            'frame_age_seconds':round(time.monotonic()-w.captured,2) if w.captured else None} for w in workers}}

    def close(self):
        self.stop_event.set()
        with self.lock:workers=list(self.workers.values())
        for worker in workers:worker.stop_event.set();worker.online=False
        for worker in workers:worker.stop()
        if self.thread:self.thread.join(timeout=3)
        self.evidence.close()


manager=TunnelManager()
