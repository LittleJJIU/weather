"""Tunnel-only sources, scheduling and authenticated alert evidence."""
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
import cv2
from fastapi import APIRouter,Depends,File,HTTPException,Query,Response,UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from app.api.v1.auth import require_admin
from app.api.v1.tunnel import allowed_user
from app.core.database import get_db
from app.models.tunnel_environment import TunnelSection
from app.models.tunnel_monitoring import TunnelAlert,TunnelCamera
from app.services.tunnel.live.alerts import alert_dict,get_alert
from app.services.tunnel.live.manager import manager
from app.services.tunnel.live.schemas import AlertUpdate,CameraInput,CameraUpdate,Configuration,RunInput,SchedulePolicy
from app.services.tunnel.live.storage import existing_file,media_path

router=APIRouter(prefix='/tunnel',tags=['tunnel-monitoring'],dependencies=[Depends(allowed_user)])


def source(db,identity):
    row=db.query(TunnelCamera).filter_by(id=identity).first()
    if row is None:raise HTTPException(404,'视频源不存在')
    return row


def camera_dict(row):
    return {'id':row.id,'name':row.name,'section_id':row.section_id,'source_kind':row.source_kind,
            'configuration':row.configuration,'running':row.running}


def check_section(db,identity):
    if identity and db.query(TunnelSection).filter_by(id=identity).with_for_update().first() is None:
        raise HTTPException(404,'区段不存在')


@router.get('/sources')
def sources(response:Response,db:Session=Depends(get_db),user=Depends(allowed_user)):
    response.headers['Cache-Control']='private, no-store'
    return {'items':[camera_dict(c) for c in db.query(TunnelCamera).filter(TunnelCamera.source_kind.in_(['rtsp','upload'])).order_by(TunnelCamera.created_at)],
            'runtime':manager.snapshot(),'can_manage':user.role=='admin'}


@router.post('/sources',dependencies=[Depends(require_admin)],status_code=201)
def create_source(value:CameraInput,db:Session=Depends(get_db)):
    with manager.lock:
        if db.query(TunnelCamera).filter(TunnelCamera.source_kind.in_(['rtsp','upload'])).count()>=9:raise HTTPException(409,'最多接入9路隧道视频源')
        check_section(db,value.section_id)
        if value.source_kind=='rtsp':
            try:
                uri=urlsplit(value.source_ref)
                if uri.scheme not in {'rtsp','rtsps'} or not uri.hostname or uri.fragment:raise ValueError()
                uri.port
            except ValueError:raise HTTPException(422,'请输入有效的 RTSP 视频地址')
        row=TunnelCamera(id=uuid4().hex,name=value.name,section_id=value.section_id,source_kind=value.source_kind,
            source_ref=value.source_ref,configuration=value.configuration.dict(),running=False)
        db.add(row);db.commit();return camera_dict(row)


def validate_upload(path):
    cap=cv2.VideoCapture(str(path))
    try:
        ok,frame=cap.read()
        if not ok or frame is None or frame.shape[0]*frame.shape[1]>8_000_000:raise HTTPException(422,'视频无法读取或分辨率超出限制')
    finally:cap.release()


@router.post('/sources/upload',dependencies=[Depends(require_admin)],status_code=201)
async def upload_source(file:UploadFile=File(...),db:Session=Depends(get_db)):
    suffix=Path(file.filename or '').suffix.lower()
    if suffix not in {'.mp4','.webm','.mov'}:raise HTTPException(415,'请选择 MP4、WebM 或 MOV 视频')
    relative=f'media/{uuid4().hex}{suffix}';path=media_path(relative);path.parent.mkdir(parents=True,exist_ok=True)
    size=0
    try:
        with path.open('wb') as output:
            while chunk:=await file.read(1024*1024):
                size+=len(chunk)
                if size>500*1024*1024:raise HTTPException(413,'视频不能超过500 MiB')
                output.write(chunk)
        await run_in_threadpool(validate_upload,path)
        with manager.lock:
            if db.query(TunnelCamera).filter(TunnelCamera.source_kind.in_(['rtsp','upload'])).count()>=9:raise HTTPException(409,'最多接入9路隧道视频源')
            row=TunnelCamera(id=uuid4().hex,name=(Path(file.filename).stem or '视频')[:80],source_kind='upload',
                source_ref=relative,configuration=Configuration().dict(),running=False)
            db.add(row);db.commit();return camera_dict(row)
    except Exception:
        db.rollback();path.unlink(missing_ok=True);raise
    finally:await file.close()


@router.put('/sources/{identity}',dependencies=[Depends(require_admin)])
def update_source(identity:str,value:CameraUpdate,db:Session=Depends(get_db)):
    check_section(db,value.section_id);row=source(db,identity)
    row.name=value.name;row.section_id=value.section_id;row.configuration=value.configuration.dict()
    db.commit();manager.update(identity);return camera_dict(row)


@router.put('/sources/{identity}/running',dependencies=[Depends(require_admin)])
def run_source(identity:str,value:RunInput,db:Session=Depends(get_db)):
    row=source(db,identity);row.running=value.running;db.commit()
    try:
        if value.running:manager.activate(identity)
        else:manager.stop_source(identity)
    except Exception:
        row.running=False;db.commit();raise HTTPException(409,'无法启动视频源，请检查设备连接与视频文件')
    return camera_dict(row)


@router.delete('/sources/{identity}',dependencies=[Depends(require_admin)],status_code=204)
def delete_source(identity:str,db:Session=Depends(get_db)):
    row=source(db,identity);manager.stop_source(identity)
    with manager.lock:worker=manager.workers.get(identity)
    if worker and worker.inflight:raise HTTPException(409,'处理任务尚未结束，视频源已停止，请稍后移除')
    if db.query(TunnelAlert).filter(TunnelAlert.source_id==identity,TunnelAlert.evidence_status.in_(['waiting','recording'])).with_for_update().first():
        raise HTTPException(409,'关联证据录制中，视频源已停止，请稍后移除')
    relative=row.source_ref if row.source_kind=='upload' else None
    db.delete(row);db.commit()
    with manager.lock:manager.workers.pop(identity,None)
    if relative:media_path(relative).unlink(missing_ok=True)


@router.get('/sources/{identity}/frame')
def source_frame(identity:str,response:Response,raw:bool=False,db:Session=Depends(get_db)):
    source(db,identity)
    with manager.lock:worker=manager.workers.get(identity)
    packet=worker.view(raw) if worker else None
    response.headers['Cache-Control']='private, no-store'
    return {'packet':packet}


@router.put('/scheduling',dependencies=[Depends(require_admin)])
def scheduling(value:SchedulePolicy):
    manager.scheduler.configure(value);return manager.snapshot()


@router.get('/alerts')
def alerts(response:Response,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100),
           status:str|None=Query(None,regex='^(pending|confirmed|ignored)$'),section_id:str|None=None,
           source_id:str|None=None,db:Session=Depends(get_db)):
    query=db.query(TunnelAlert)
    if status:query=query.filter_by(status=status)
    if section_id:query=query.filter_by(section_id=section_id)
    if source_id:query=query.filter_by(source_id=source_id)
    response.headers['Cache-Control']='private, no-store'
    return {'items':[alert_dict(a) for a in query.order_by(TunnelAlert.occurred_at.desc(),TunnelAlert.id).offset(offset).limit(limit)],
            'total':query.count(),'offset':offset,'limit':limit}


@router.put('/alerts/{identity}')
def update_alert(identity:str,value:AlertUpdate,user=Depends(allowed_user),db:Session=Depends(get_db)):
    row=get_alert(db,identity);row.status=value.status;row.handling_note=value.note
    row.handled_by=user.id;row.handled_at=datetime.utcnow();db.commit();return alert_dict(row)


@router.get('/alerts/{identity}/{kind}')
def evidence(identity:str,kind:str,db:Session=Depends(get_db)):
    row=get_alert(db,identity)
    if kind not in {'video','snapshot'}:raise HTTPException(404,'文件不存在')
    relative=row.video_file if kind=='video' else row.snapshot_file
    if not relative:raise HTTPException(404,'证据尚未生成')
    return FileResponse(existing_file(relative),media_type='video/mp4' if kind=='video' else 'image/jpeg',
                        headers={'Cache-Control':'private, no-store'})


@router.delete('/alerts/{identity}',dependencies=[Depends(require_admin)],status_code=204)
def delete_alert(identity:str,db:Session=Depends(get_db)):
    row=get_alert(db,identity)
    if row.evidence_status in {'waiting','recording'}:raise HTTPException(409,'证据录制中，请稍后删除')
    files=[row.video_file,row.snapshot_file];db.delete(row);db.commit()
    for relative in files:
        if relative:media_path(relative).unlink(missing_ok=True)
