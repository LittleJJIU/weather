"""A tunnel-only, latest-frame scheduler. No Traffic policy/queues are used."""
import json
import math
import threading
import time
from app.core.paths import runtime_config_path
from .schemas import SchedulePolicy


class TunnelScheduler:
    def __init__(self, path=None):
        self.path = path or runtime_config_path('tunnel_scheduling.json')
        self.lock = threading.RLock()
        self.policy = SchedulePolicy()
        try:
            if self.path.is_file(): self.policy = SchedulePolicy.parse_raw(self.path.read_bytes())
        except (ValueError, OSError): pass
        self.allocated = {}
        self.costs = {}
        self.observations = {}
        self.last_plan = 0

    def configure(self, policy):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(policy.json(), encoding='utf8')
            temporary.replace(self.path)
            self.policy = policy
            self.last_plan = 0

    def observe(self, identity, milliseconds):
        # Cold CUDA/model initialization is not a steady-state capacity sample.
        if math.isfinite(milliseconds) and 0 < milliseconds <= 120000:
            with self.lock:
                count=self.observations.get(identity,0)
                self.observations[identity]=count+1
                if count==0 and milliseconds>=2000:return
                old = self.costs.get(identity, milliseconds)
                self.costs[identity] = old * .8 + milliseconds * .2

    def plan(self, cameras, now=None):
        now = time.monotonic() if now is None else now
        active = {c.identity:c for c in cameras if c.processing and c.online}
        with self.lock:
            if set(active) == set(self.allocated) and now-self.last_plan < 5:
                return dict(self.allocated)
            self.last_plan = now
            budget = self.policy.utilization * 1000
            costs = {key:self.costs.get(key, 80 if c.configuration.enhance else 40) for key,c in active.items()}
            requested = {key:c.configuration.fps for key,c in active.items()}
            if not self.policy.automatic:
                total = sum(requested.values()) or 1
                result = {key:min(fps, fps*self.policy.manual_fps/total) for key,fps in requested.items()}
            else:
                # Weighted max-min allocation in milliseconds, with unused
                # shares redistributed until every cap or the budget is reached.
                result = {key:0. for key in active}
                remaining = set(active)
                while remaining and budget > .001:
                    weight = sum(active[key].configuration.priority for key in remaining)
                    completed = []
                    for key in list(remaining):
                        share = budget*active[key].configuration.priority/weight
                        need = (requested[key]-result[key])*costs[key]
                        if need <= share:
                            result[key] = requested[key];budget -= need;completed.append(key)
                    if completed:
                        remaining.difference_update(completed)
                    else:
                        for key in remaining:
                            result[key] += budget*active[key].configuration.priority/weight/costs[key]
                        break
            self.allocated = {key:max(.000001,round(value,6)) for key,value in result.items()}
            return dict(self.allocated)
