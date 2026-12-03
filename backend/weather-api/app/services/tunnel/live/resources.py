"""Read-only, cached telemetry owned by the tunnel module."""
import subprocess
import sys
import threading
import time


class TunnelResources:
    def __init__(self):
        self.lock=threading.Lock();self.next_check=0.;self.value={'available':False,'gpus':[]}

    def snapshot(self):
        with self.lock:
            if time.monotonic()>=self.next_check:
                self.next_check=time.monotonic()+10
                threading.Thread(target=self.refresh,name='tunnel-resources',daemon=True).start()
            return self.value

    def refresh(self):
        try:
            result=subprocess.run(['nvidia-smi','--query-gpu=index,memory.free,utilization.gpu','--format=csv,noheader,nounits'],
                capture_output=True,text=True,timeout=2,creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
            gpus=[]
            if result.returncode==0:
                for line in result.stdout.splitlines():
                    try:
                        index,free,utilization=map(float,line.split(','))
                        gpus.append({'index':int(index),'free_mb':free,'utilization_percent':utilization})
                    except ValueError:continue
            value={'available':bool(gpus),'gpus':gpus,'sampled_at':time.time()}
        except (OSError,subprocess.SubprocessError):value={'available':False,'gpus':[],'sampled_at':time.time()}
        with self.lock:self.value=value
