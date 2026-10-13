"""CPU-only API regression tests; intentionally substitute inference, not model architecture."""
import importlib.util
import io
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

spec=importlib.util.spec_from_file_location('segman_realtime_test',Path(__file__).resolve().parents[1]/'app.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class RealtimeTest(unittest.TestCase):
    def setUp(self):
        self.client=m.app.test_client()
        self.jpeg=cv2.imencode('.jpg',np.zeros((32,48,3),np.uint8))[1].tobytes()
        self.service=object.__new__(m.SegMANService)
        self.service.input_size=256
        self.service._infer_lock=threading.Lock()
        self.service._inference_segmentor=lambda *args:[np.zeros((256,256),np.uint8)]
        self.service.model=None
        self.env=patch.dict(os.environ,{'SEGMAN_REALTIME_TOKEN':'x'*32});self.env.start()
        self.loaded=patch.object(m,'_service',self.service);self.loaded.start()
    def tearDown(self): self.loaded.stop();self.env.stop()
    def request(self,auth=True):
        return self.client.post('/realtime/frame',headers={'Authorization':'Bearer '+'x'*32} if auth else {},data={
            'file':(io.BytesIO(self.jpeg),'frame.jpg'),'cameraId':'left','frameId':'f1','timestamp':str(time.time())})
    def test_auth_and_frame_alignment(self):
        self.assertEqual(self.request(False).status_code,401)
        r=self.request();self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['cameraId'],'left');self.assertEqual(r.json['frameId'],'f1')
        self.assertEqual(r.json['crack_pixels'],0);self.assertTrue(r.json['mask']);self.assertTrue(r.json['overlay'])
    def test_upload_contract_remains_unchanged(self):
        r=self.client.post('/upload_image',data={'file':(io.BytesIO(self.jpeg),'frame.jpg')})
        self.assertEqual(r.status_code,200);self.assertNotIn('mask',r.json);self.assertEqual(r.json['type'],'无裂缝')
    def test_busy_model_never_queues_realtime(self):
        self.service._infer_lock.acquire()
        try: self.assertEqual(self.request().status_code,429)
        finally: self.service._infer_lock.release()
        m._realtime_gate.acquire()
        try: self.assertEqual(self.request().status_code,429)
        finally: m._realtime_gate.release()
    def test_unavailable_model_status(self):
        with patch.object(m,'get_service',side_effect=RuntimeError('CUDA not available')):
            r=self.request();self.assertEqual(r.status_code,503);self.assertEqual(r.json['status'],'cuda_unavailable')


if __name__=='__main__':unittest.main()
