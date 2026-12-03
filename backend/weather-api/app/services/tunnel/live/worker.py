"""One capture thread per source; inference always stays in the shared tunnel worker."""
import base64
from collections import deque
import threading
import time
import cv2
from .schemas import Configuration
from .rules import ProtectionEngine


def jpeg(frame, quality=90):
    ok, encoded=cv2.imencode('.jpg',frame,[cv2.IMWRITE_JPEG_QUALITY,quality])
    if not ok:raise ValueError('image encoding failed')
    return encoded.tobytes()


class CameraWorker:
    def __init__(self, row, source, ended):
        self.identity=row.id;self.name=row.name;self.section_id=row.section_id
        self.source=source;self.is_file=row.source_kind!='rtsp';self.ended=ended
        self.configuration=Configuration.parse_obj(row.configuration)
        self.lock=threading.RLock();self.stop_event=threading.Event();self.thread=None
        self.status='connecting';self.online=False;self.error='';self.sequence=0;self.processed_sequence=0
        self.frame=None;self.captured=0.;self.source_time=0.;self.packet=None;self.raw_packet=None
        self.last_processed=0.;self.last_dispatched=0.;self.actual_fps=0.;self.generation=0;self.engine=ProtectionEngine()
        self.inflight=False
        self.buffer=deque();self.buffer_bytes=0;self.started=time.monotonic();self.pending={}
        self.segments=deque([self.started])

    @property
    def processing(self):return self.configuration.enhance or self.configuration.detect

    def start(self):
        self.thread=threading.Thread(target=self.capture,name=f'tunnel-capture-{self.identity[:6]}',daemon=True)
        self.thread.start()

    def reconfigure(self, row):
        with self.lock:
            self.configuration=Configuration.parse_obj(row.configuration);self.name=row.name;self.section_id=row.section_id
            self.generation+=1;self.packet=None;self.engine=ProtectionEngine();self.processed_sequence=0

    def capture(self):
        cap=None;last_buffer=0.
        try:
            while not self.stop_event.is_set():
                cap=cv2.VideoCapture(self.source,cv2.CAP_FFMPEG,
                    [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,4000,cv2.CAP_PROP_READ_TIMEOUT_MSEC,4000])
                if not cap.isOpened():
                    self.online=False;self.status='offline';self.error='视频源连接失败'
                    cap.release()
                    if self.is_file:break
                    self.stop_event.wait(5);continue
                fps=cap.get(cv2.CAP_PROP_FPS)
                fps=fps if 1<=fps<=60 else 25
                start=time.monotonic();index=0
                while not self.stop_event.is_set():
                    if self.is_file and self.stop_event.wait(max(0,start+index/fps-time.monotonic())):break
                    ok,frame=cap.read()
                    if not ok or frame is None:break
                    index+=1;now=time.monotonic()
                    if frame.shape[0]*frame.shape[1]>8_000_000:raise ValueError('frame too large')
                    with self.lock:
                        self.frame=frame;self.captured=now;self.source_time=index/fps if self.is_file else now-self.started
                        self.sequence+=1;self.online=True;self.status='running';self.error=''
                    if now-last_buffer>=1/12:
                        last_buffer=now;raw=jpeg(frame)
                        h,w=frame.shape[:2];scale=min(1,self.configuration.maxEdge/max(h,w))
                        preview=frame if scale==1 else cv2.resize(frame,(round(w*scale),round(h*scale)))
                        image=raw if scale==1 else jpeg(preview,82)
                        with self.lock:
                            self.buffer.append((now,raw));self.buffer_bytes+=len(raw)
                            while self.buffer and (now-self.buffer[0][0]>12 or self.buffer_bytes>24*1024*1024):
                                self.buffer_bytes-=len(self.buffer.popleft()[1])
                            while self.buffer and len(self.segments)>1 and self.segments[1]<=self.buffer[0][0]:
                                self.segments.popleft()
                            self.raw_packet={'image':'data:image/jpeg;base64,'+base64.b64encode(image).decode(),
                                'width':preview.shape[1],'height':preview.shape[0],'detections':[],
                                'frameId':self.sequence,'timestamp':self.source_time,'enhancementApplied':False,
                                'enhancementMs':0,'detectionMs':0,'processingMs':0}
                    # A short uploaded clip must not finish while its first
                    # model/CUDA context is still loading. Hold its first frame
                    # and resume the source clock after the first result.
                    if self.is_file and self.processing and self.processed_sequence==0:
                        waiting=time.monotonic()
                        while self.processing and self.processed_sequence==0 and not self.stop_event.is_set():
                            if time.monotonic()-waiting>60:raise TimeoutError('initial processing timeout')
                            self.stop_event.wait(.05)
                        start=time.monotonic()-index/fps
                cap.release();cap=None
                if self.stop_event.is_set():break
                if self.is_file:
                    if not index:raise ValueError('video contains no readable frames')
                    # A new pass is a discontinuity, not a vehicle/person jump.
                    # Reject old inference results and start a fresh tracker.
                    with self.lock:
                        self.generation+=1;self.engine=ProtectionEngine()
                        self.frame=None;self.packet=None;self.raw_packet=None
                        self.segments.append(time.monotonic())
                    continue
                self.online=False;self.status='offline';self.error='视频源已断开';self.stop_event.wait(3)
        except Exception:
            self.status='failed';self.error='视频源读取失败';self.online=False
        finally:
            if cap is not None:cap.release()
            if self.stop_event.is_set():self.status='stopped'
            self.ended(self)

    def sample(self):
        with self.lock:
            if self.frame is None or self.sequence==self.processed_sequence:return None
            return self.frame,self.captured,self.source_time,self.sequence,self.generation,self.configuration,self.engine

    def accept(self, result, captured, sequence, generation):
        with self.lock:
            if generation!=self.generation or self.stop_event.is_set():return False
            delta=time.monotonic()-self.last_processed
            self.actual_fps=(self.actual_fps*.75+min(100,1/delta)*.25) if self.last_processed else 0
            self.last_processed=time.monotonic();self.processed_sequence=sequence;self.packet=result
            self.error='';return True

    def view(self, raw=False):
        with self.lock:
            # Both image and boxes come from this exact inference response.
            packet=self.raw_packet if raw or not self.processing else self.packet or self.raw_packet
            return dict(packet) if packet else None

    def stop(self):
        self.stop_event.set();self.online=False
        if self.thread:self.thread.join(timeout=5)
        self.status='stopped'
