"""Bounded, private raw-frame evidence with a measured timestamp timeline."""
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import threading
import cv2
import numpy as np
from app.models.tunnel_monitoring import TunnelAlert
from .storage import media_path


class EvidenceWriter:
    def __init__(self, sessions):
        self.sessions=sessions
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='tunnel-evidence')
        self.slots=threading.BoundedSemaphore(6)

    def submit(self, identity, frames, note='', trigger=None):
        if not self.slots.acquire(blocking=False):
            self.finish(identity,'failed',note='证据编码繁忙')
            return
        future=self.pool.submit(self.write,identity,frames,note,trigger)
        future.add_done_callback(lambda _:self.slots.release())

    def finish(self, identity, status, video=None, snapshot=None, note=''):
        with self.sessions() as db:
            row=db.query(TunnelAlert).filter_by(id=identity).first()
            if row:
                row.evidence_status=status;row.evidence_note=note
                row.video_file=video;row.snapshot_file=snapshot;db.commit()

    def write(self, identity, frames, note, trigger=None):
        writer=None;relative=f'evidence/{identity}.mp4';target=media_path(relative)
        snapshot=f'evidence/{identity}.jpg';temporary=target.with_suffix('.writing.mp4')
        try:
            if not frames:raise ValueError('empty evidence')
            target.parent.mkdir(parents=True,exist_ok=True)
            selected=min(frames,key=lambda item:abs(item[0]-trigger)) if trigger is not None else frames[len(frames)//2]
            media_path(snapshot).write_bytes(selected[1])
            first=cv2.imdecode(np.frombuffer(frames[0][1],np.uint8),cv2.IMREAD_COLOR)
            if first is None:raise ValueError('invalid evidence')
            h,w=first.shape[:2];w-=w%2;h-=h%2
            if len(frames)<2 or frames[-1][0]-frames[0][0]<.2:
                self.finish(identity,'unavailable',snapshot=snapshot,note='仅有静态画面，已保存触发截图');return
            import imageio_ffmpeg
            writer=imageio_ffmpeg.write_frames(str(temporary),(w,h),fps=30,codec='libx264',pix_fmt_in='bgr24',
                pix_fmt_out='yuv420p',macro_block_size=2,ffmpeg_log_level='error',
                output_params=['-preset','veryfast','-crf','18','-threads','1','-movflags','+faststart'])
            writer.send(None);times=[f[0] for f in frames];last=-1;image=None
            count=max(1,round((times[-1]-times[0])*30))
            for index in range(count):
                selected=max(0,bisect_right(times,times[0]+index/30)-1)
                if selected!=last:
                    image=cv2.imdecode(np.frombuffer(frames[selected][1],np.uint8),cv2.IMREAD_COLOR);last=selected
                    if image is None:raise ValueError('invalid frame')
                    if image.shape[:2]!=(h,w):image=cv2.resize(image,(w,h))
                writer.send(np.ascontiguousarray(image[:h,:w]).tobytes())
            writer.close();writer=None;temporary.replace(target)
            self.finish(identity,'ready',video=relative,snapshot=snapshot,note=note)
        except Exception:
            if writer:
                try:writer.close()
                except Exception:pass
            temporary.unlink(missing_ok=True)
            self.finish(identity,'failed',snapshot=snapshot if media_path(snapshot).is_file() else None,note='证据录像生成失败')

    def close(self):
        self.pool.shutdown(wait=False,cancel_futures=True)
