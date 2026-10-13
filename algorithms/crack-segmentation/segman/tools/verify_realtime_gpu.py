import importlib.util
import io
import os
import time
import unittest

import cv2
import numpy as np

from pathlib import Path
import sys

def main():
    spec=importlib.util.spec_from_file_location('segman_robot_test_app',str(Path(__file__).resolve().parents[1]/'app.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    os.environ['SEGMAN_REALTIME_TOKEN']='t'*32
    client=m.app.test_client()
    frame=np.full((360,640,3),125,np.uint8)
    cv2.line(frame,(120,100),(200,330),(15,15,15),3)
    jpeg=cv2.imencode('.jpg',frame)[1].tobytes()
    assert client.post('/realtime/frame').status_code==401
    start=time.monotonic()
    health=client.get('/health')
    assert health.status_code==200,health.json
    print('Loaded real model:',health.json['architecture'],health.json['device'],'loadSeconds',round(time.monotonic()-start,2),flush=True)
    latencies=[]
    for i in range(12):
        result=client.post('/realtime/frame',headers={'Authorization':'Bearer '+'t'*32},data={
            'file':(io.BytesIO(jpeg),'frame.jpg'),'cameraId':'demo-left','frameId':str(i),'timestamp':str(time.time())})
        assert result.status_code==200,result.json
        value=result.json
        assert value['cameraId']=='demo-left' and value['frameId']==str(i) and value['mask'] and value['overlay']
        latencies.append(value['inferenceMs'])
    print('Real GPU frames:',len(latencies),'inferenceMs min/avg/max',min(latencies),round(sum(latencies)/len(latencies),2),max(latencies),flush=True)
    image=client.post('/upload_image',data={'file':(io.BytesIO(jpeg),'test.jpg')})
    assert image.status_code==200 and 'segmented_image' in image.json and 'mask' not in image.json
    batch=client.post('/upload_batch',data={'files':[(io.BytesIO(jpeg),'test.jpg')]})
    assert batch.status_code==200,batch.json
    print('Existing image / batch upload contracts passed',flush=True)
    # Short existing video upload; keeps the original response contract.
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        p=os.path.join(temp,'sample.mp4')
        writer=cv2.VideoWriter(p,cv2.VideoWriter_fourcc(*'mp4v'),4,(640,360))
        for _ in range(4):writer.write(frame)
        writer.release()
        with open(p,'rb') as video:
            response=client.post('/upload_video',data={'file':(video,'sample.mp4')})
        assert response.status_code==200 and response.mimetype=='video/mp4' and len(response.data)>0
    print('Existing video upload passed',flush=True)
    # Reuse the already-loaded singleton through real HTTP while the isolated video workers run.
    from werkzeug.serving import make_server
    import threading
    import argparse
    parser=argparse.ArgumentParser(description='Real GPU regression and bounded realtime video test; never controls robots')
    parser.add_argument('--seconds',type=int,default=60)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[4]
    sys.path.insert(0,str(root/'backend/weather-api'))
    from app.robot_video.capture import create_demo
    from app.robot_video.manager import RobotVideoManager
    server=make_server('127.0.0.1',0,m.app,threaded=True)
    server_thread=threading.Thread(target=server.serve_forever,daemon=True);server_thread.start()
    os.environ['ROBOT_SEGMAN_URL']=f'http://127.0.0.1:{server.server_port}'
    os.environ['ROBOT_INFERENCE_FPS']='2'
    manager=RobotVideoManager()
    try:
        with tempfile.TemporaryDirectory() as temp:
            demo=str(Path(temp)/'demo.mp4');create_demo(demo)
            manager.sources={cid:{'id':cid,'robotId':'test-robot','name':'DEMO','position':pos,'sourceType':'demo','sourceConfig':{'path':demo},'enabled':True}
                             for cid,pos in [('test-left','left'),('test-right','right')]}
            for target in (manager._collect_loop,manager._inference_loop):
                thread=threading.Thread(target=target,daemon=True);manager.threads.append(thread);thread.start()
            for cid in manager.sources:
                manager.subscribe(cid,'client',True)
                start=time.monotonic();seen=set();inputs=set();latency=[];infer=[]
                while time.monotonic()-start<args.seconds/2:
                    f=manager.snapshot(cid,True)
                    if f.get('original'):inputs.add(f['frameId'])
                    result=f.get('inference')
                    if result and result['frameId'] not in seen:
                        assert result['cameraId']==cid
                        assert result['mask'] and result['overlay']
                        seen.add(result['frameId']);latency.append(result['latencyMs']);infer.append(result['inferenceMs'])
                    assert len(manager.results)<=1 and len(manager.workers)<=1
                    time.sleep(.03)
                duration=time.monotonic()-start
                assert len(seen)>=max(2,args.seconds/4),f'No sustained inference: {manager.model}'
                assert len(seen)/duration<=2.15, 'Inference FPS limit exceeded'
                print('Video pipeline',cid,'rawFrames',len(inputs),'AI frames',len(seen),
                      'measured AI FPS',round(len(seen)/duration,2),'inputFPS',f['inputFps'],
                      'inferenceMs avg',round(sum(infer)/len(infer),2),'latencyMs avg/max',round(sum(latency)/len(latency),2),max(latency),flush=True)
                worker=manager.workers[cid]
                manager.unsubscribe(cid,'client');assert not worker.process.is_alive()
                assert not manager.results and manager.ai_camera is None
            # Algorithm outage is explicit while raw video continues.
            server.shutdown();server.server_close()
            manager.subscribe('test-left','client',True)
            stop=time.monotonic()+5
            while time.monotonic()<stop and manager.model['status']!='algorithm_offline':time.sleep(.05)
            assert manager.model['status']=='algorithm_offline'
            f=manager.snapshot('test-left',True);assert f.get('original') and f['status']=='online'
            manager.set_ai('test-left','client',False)
            before=manager.snapshot('test-left')['frameId'];time.sleep(.5)
            assert manager.snapshot('test-left')['frameId']!=before
            print('Algorithm offline / AI off preserves original preview; resources released; bounded slots verified',flush=True)
    finally:
        manager.close()
        server.shutdown();server.server_close()


if __name__=='__main__': main()
