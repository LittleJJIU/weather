#!/usr/bin/env python3
"""Authenticated, video-only smoke check against running Weather; never dispatches motion."""
import argparse
import asyncio
import json
import os
import time
from pathlib import Path
import sys

import requests
import websockets
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.robot_video.capture import create_demo


async def check(base, token, robot, seconds, ai):
    headers={'Authorization': 'Bearer '+token}
    http=requests.Session(); http.trust_env=False
    with http:
        listing=http.get(base+'/robot-video/cameras/'+robot,headers=headers,timeout=5)
        listing.raise_for_status(); cameras=listing.json()['cameras']
        assert len(cameras)>=1, 'No cameras; apply migration/configure metadata token'
        for camera in cameras:
            if not camera['enabled']:
                assert camera['status']=='offline' and camera['unavailableReason']
        for camera in [c for c in cameras if c['enabled']][:2]:
            response=http.post(base+'/robot-video/tickets',headers=headers,json={'robotId':robot,'cameraId':camera['id'],'ai':ai},timeout=5)
            response.raise_for_status(); ticket=response.json()['ticket']
            wsbase=base.replace('https://','wss://',1).replace('http://','ws://',1)
            count,inferred,frame_ids,first,last=0,0,set(),None,None
            async with websockets.connect(wsbase+'/robot-video/ws?ticket='+ticket,max_size=8*1024*1024) as ws:
                end=time.monotonic()+seconds
                while time.monotonic()<end:
                    message=json.loads(await asyncio.wait_for(ws.recv(),timeout=10))
                    assert message['cameraId']==camera['id'], 'Wrong camera result'
                    if message.get('original') and message['frameId'] not in frame_ids:
                        count+=1; frame_ids.add(message['frameId']);last=time.monotonic();first=first or last
                    result=message.get('inference')
                    if result:
                        assert result['cameraId']==camera['id'] and result['mask'] and result['overlay']
                        inferred+=1
                assert count>5, f"Video unavailable: {message.get('unavailableReason')}"
                if ai:
                    assert inferred>0, f"No real inference: {message.get('model')}"
                print(camera['id'], 'DEMO' if camera['sourceType']=='demo' else 'REAL SOURCE',
                      'frames',count,'received FPS',round((count-1)/max(.01,last-first),2),
                      'AI messages',inferred,'model',message['model']['status'])
    print('Camera switch / preview smoke check passed. No motion API called.')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base',default='http://127.0.0.1:8002');p.add_argument('--robot',default='go1-01')
    p.add_argument('--seconds',type=int,default=20);p.add_argument('--ai',action='store_true')
    p.add_argument('--generate-demo',metavar='PATH')
    a=p.parse_args()
    if a.generate_demo:
        create_demo(a.generate_demo);print('Labelled DEMO video generated');return
    token=os.getenv('WEATHER_ACCESS_TOKEN','')
    if not token: p.error('Set WEATHER_ACCESS_TOKEN from an existing login')
    asyncio.run(check(a.base,token,a.robot,a.seconds,a.ai))


if __name__=='__main__': main()
