"""Per-tool three-state breaker: atomic Redis state with thread-safe local fallback."""
import threading
import time
from dataclasses import dataclass
from uuid import uuid4

BREAKER_NAMESPACE = 'inspection:tools:breaker:v1:'

# Redis TIME is shared across workers. A generation fences late completions;
# a probe deadline handles crashed/timed-out HALF_OPEN owners without two probes.
BREAKER_SCRIPT = r'''
local values = redis.call('HMGET', KEYS[1], 'state', 'failures', 'generation', 'opened', 'deadline')
local s = {state=values[1] or 'CLOSED', failures=tonumber(values[2]) or 0,
           generation=values[3] or ARGV[7], opened=tonumber(values[4]) or 0, deadline=tonumber(values[5]) or 0}
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2])/1000000
local op, threshold, recovery, duration = ARGV[1], tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4])
local allowed = 0
if s.state == 'HALF_OPEN' and now >= s.deadline then
  s.state='OPEN'; s.opened=now; s.generation=ARGV[7]
end
if op == 'allow' then
  if s.state == 'CLOSED' then allowed=1
  elseif s.state == 'OPEN' and now-s.opened >= recovery then
    s.state='HALF_OPEN'; s.generation=ARGV[7]; s.deadline=now+duration; allowed=1
  end
elseif s.generation == ARGV[5] then
  if op == 'success' then
    s.failures=0
    if s.state == 'HALF_OPEN' then s.generation=ARGV[7] end
    s.state='CLOSED'
  elseif op == 'failure' then
    s.failures=s.failures+1
    if s.state == 'HALF_OPEN' or s.failures >= threshold then
      s.state='OPEN'; s.opened=now; s.generation=ARGV[7]
    end
  elseif op == 'neutral' and s.state == 'HALF_OPEN' then
    s.state='OPEN'; s.opened=now; s.generation=ARGV[7]
  end
end
redis.call('HSET', KEYS[1], 'state', s.state, 'failures', s.failures,
           'generation', s.generation, 'opened', s.opened, 'deadline', s.deadline)
return {allowed, s.generation, s.state}
'''


@dataclass(frozen=True)
class Permit:
    allowed: bool
    generation: str
    state: str
    backend: str


@dataclass(frozen=True)
class BreakerConfig:
    """Minimal breaker contract shared by tools and non-tool backends."""
    failure_threshold: int = 5
    recovery_seconds: float = 60.0
    timeout_seconds: float = 30.0


class CircuitBreaker:
    def __init__(self, redis_client=None, clock=time.monotonic, namespace=BREAKER_NAMESPACE):
        self.client, self.clock = redis_client, clock
        self.namespace = namespace
        self._lock, self._states = threading.Lock(), {}

    def _redis(self, name, spec, op, generation=''):
        return self.client.eval(BREAKER_SCRIPT, 1, self.namespace + name,
                                op, spec.failure_threshold, spec.recovery_seconds,
                                spec.timeout_seconds + 5, generation, '', uuid4().hex)

    def acquire(self, name, spec):
        if self.client is not None:
            try:
                allowed, generation, state = self._redis(name, spec, 'allow')
                if isinstance(generation, bytes): generation = generation.decode()
                if isinstance(state, bytes): state = state.decode()
                return Permit(bool(allowed), generation, state, 'redis')
            except Exception:
                pass
        with self._lock:
            now = self.clock()
            s = self._states.setdefault(name, dict(state='CLOSED', failures=0, generation=uuid4().hex))
            if s['state'] == 'HALF_OPEN' and now >= s['deadline']:
                s.update(state='OPEN', opened=now, generation=uuid4().hex)
            if s['state'] == 'OPEN' and now - s['opened'] >= spec.recovery_seconds:
                s.update(state='HALF_OPEN', deadline=now + spec.timeout_seconds + 5, generation=uuid4().hex)
                allowed = True
            else:
                allowed = s['state'] == 'CLOSED'
            return Permit(allowed, s['generation'], s['state'], 'process')

    def record(self, name, spec, permit, outcome):
        if not permit.allowed:
            return
        if permit.backend == 'redis':
            try:
                self._redis(name, spec, outcome, permit.generation)
            except Exception:
                pass  # Shared result is uncertain; do not overwrite another generation.
            return
        with self._lock:
            s = self._states.get(name)
            if s is None or s['generation'] != permit.generation:
                return
            if s['state'] == 'HALF_OPEN' and self.clock() >= s['deadline']:
                s.update(state='OPEN', opened=self.clock(), generation=uuid4().hex)
                return
            if outcome == 'success':
                s.update(failures=0, state='CLOSED')
                if permit.state == 'HALF_OPEN': s['generation'] = uuid4().hex
            elif outcome == 'failure':
                s['failures'] += 1
                if s['state'] == 'HALF_OPEN' or s['failures'] >= spec.failure_threshold:
                    s.update(state='OPEN', opened=self.clock(), generation=uuid4().hex)
            elif outcome == 'neutral' and s['state'] == 'HALF_OPEN':
                s.update(state='OPEN', opened=self.clock(), generation=uuid4().hex)

    def snapshot(self, name):
        """Return diagnostic state without acquiring or consuming a probe."""
        if self.client is not None:
            try:
                raw = self.client.hgetall(self.namespace + name)
                if raw:
                    decoded = {(key.decode() if isinstance(key, bytes) else key):
                               (value.decode() if isinstance(value, bytes) else value)
                               for key, value in raw.items()}
                    return {'state': decoded.get('state', 'CLOSED'),
                            'failures': int(decoded.get('failures', 0)), 'backend': 'redis'}
            except Exception:
                pass
        with self._lock:
            state = self._states.get(name)
            if state is None:
                return {'state': 'CLOSED', 'failures': 0, 'backend': 'process'}
            return {'state': state['state'], 'failures': state['failures'], 'backend': 'process'}
