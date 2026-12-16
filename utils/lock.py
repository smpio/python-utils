# TODO: refactor, remove django dependency

import time
import math
import logging
import itertools
import threading
from uuid import uuid4
from redlock import RedLock
from contextlib import contextmanager
from django.core.cache import cache as django_cache

from utils.redis import get_blocking_redis_client, get_redis_connection

log = logging.getLogger(__name__)
DEFAULT_TIMEOUT = 300
long_lock_ttl = 30
_reentrant_locks = threading.local()


class RateLimitWaitTimeout(TimeoutError):
    """No rate-limit permit was acquired in the allowed time; the request must not run."""


@contextmanager
def get_lock(lockname, timeout=DEFAULT_TIMEOUT, retry_times=1, retry_delay=200, reentrant=False):
    """Acquire a Redis lock, optionally allowing nesting in the owning thread."""
    redis_client = get_redis_connection()
    if reentrant:
        held_locks = getattr(_reentrant_locks, 'held', None)
        if held_locks is None:
            held_locks = _reentrant_locks.held = set()
        lock_id = (redis_client.connection_pool, lockname)
        if lock_id in held_locks:
            yield True
            return

    if timeout is None:
        # redlock doesn't support infinite timeout
        # anyway it's bad idea to have infinite lock
        timeout = DEFAULT_TIMEOUT

    lock = RedLock(lockname, [redis_client], retry_times=retry_times, retry_delay=int(retry_delay),
                   ttl=int(timeout * 1000))
    got_lock = lock.acquire()
    if got_lock and reentrant:
        held_locks.add(lock_id)
    try:
        yield got_lock
    finally:
        if got_lock:
            if reentrant:
                held_locks.remove(lock_id)
            lock.release()


@contextmanager
def get_long_lock(lockname, retry_times=1, retry_delay=200):
    redis_client = get_redis_connection()

    ttl = int(long_lock_ttl * 1000)
    lock = RedLock(lockname, [redis_client], retry_times=retry_times, retry_delay=retry_delay, ttl=ttl)
    got_lock = lock.acquire()

    if got_lock:
        thread = LongLockUpdateThread(lock)
        thread.start()

    try:
        yield got_lock
    finally:
        if got_lock:
            lock.release()
            thread.stop()


class LongLockUpdateThread(threading.Thread):
    def __init__(self, lock):
        super().__init__(daemon=True)
        self.lock = lock
        self.do_loop = True

    def stop(self):
        self.do_loop = False

    def run(self):
        delay = self.lock.ttl * 0.5 / 1000

        while self.do_loop:
            for node in self.lock.redis_nodes:
                node.set(self.lock.resource, self.lock.lock_key, px=self.lock.ttl)
            time.sleep(delay)


def get_lock_function(name_prefix, default_timeout=None, name_separator=':', *,
                      retry_times=1, retry_delay=200, reentrant=False):
    @contextmanager
    def func(*name_parts, **kwargs):
        name_parts = itertools.chain((name_prefix,), name_parts)
        lockname = name_separator.join(str(part) for part in name_parts)
        with get_lock(lockname, timeout=kwargs.get('timeout', default_timeout),
                      retry_times=kwargs.get('retry_times', retry_times),
                      retry_delay=kwargs.get('retry_delay', retry_delay),
                      reentrant=kwargs.get('reentrant', reentrant)) as lock:
            yield lock
    return func


def get_long_lock_function(name_prefix, name_separator=':'):
    @contextmanager
    def func(*name_parts, **kwargs):
        name_parts = itertools.chain((name_prefix,), name_parts)
        lockname = name_separator.join(str(part) for part in name_parts)
        with get_long_lock(lockname) as lock:
            yield lock
    return func


class DistributedRateLimiter:
    """
    Allows you to run some code at specified rate.
    Usable only for high rates (> 1 Hz), because it blocks current thread.
    Requires Redis at least 2.6 (with Lua).
    """

    _script_map = {}
    _script_src = """
    local current_time = tonumber(ARGV[1])
    local min_delay = tonumber(ARGV[2])

    local wait, next_call_time

    local last_call_time = redis.call('GET', KEYS[1])
    if last_call_time then
        last_call_time = tonumber(last_call_time)
        next_call_time = last_call_time + min_delay
        if next_call_time > current_time then
            wait = next_call_time - current_time
        else
            wait = 0
            next_call_time = current_time
        end
    else
        wait = 0
        next_call_time = current_time
    end

    redis.call('SET', KEYS[1], next_call_time)
    redis.call('EXPIRE', KEYS[1], math.ceil(wait + min_delay))
    return tostring(wait)
    """

    def __init__(self, max_rate_hz, name='', redis_client=None):
        if redis_client is None:
            redis_client = get_redis_connection()
        self._client = redis_client
        try:
            self._script = self._script_map[self._client]
        except KeyError:
            self._script = self._script_map[self._client] = self._client.register_script(self._script_src)
        self._max_rate = self._min_delay = 0
        self.max_rate_hz = max_rate_hz  # invoke setter
        self.name = name

    @property
    def max_rate_hz(self):
        return self._max_rate

    @max_rate_hz.setter
    def max_rate_hz(self, value):
        self._max_rate = value
        self._min_delay = 1.0 / float(value)

    def wait(self, key=None):
        if key:
            redis_key = f'last:{self.name}:{key}'
            log.debug('Requesting %s time frame for key %s...', self.name, key)
        else:
            redis_key = f'last:{self.name}'
            log.debug('Requesting %s time frame...', self.name)

        redis_time = float('%d.%06d' % self._client.time())
        log.debug('Redis time: %s', redis_time)

        delay = float(self._script(keys=[redis_key], args=[redis_time, self._min_delay]))
        if delay > 0:
            if key:
                log.debug('%s rate limit hit for key %s! Sleeping for %s seconds', self.name, key, delay)
            else:
                log.debug('%s rate limit hit! Sleeping for %s seconds', self.name, delay)
            time.sleep(delay)
        else:
            log.debug('Continue without delay')


class LockingRateLimiter:
    def __init__(self, max_rate_hz, name):
        self.max_rate_hz = max_rate_hz
        self.name = name

    @contextmanager
    def get_time_frame(self, key=None, max_wait=None):
        raise NotImplementedError


class FakeLockingRateLimiter(LockingRateLimiter):
    @contextmanager
    def get_time_frame(self, key=None, max_wait=None):
        yield


# Keep the deployed numeric list and :exists keys. Legacy BLPOP callers and
# lease callers always contend for the same permit.
_ACQUIRE_LEASE = '''
local queue, marker, owner = KEYS[1], KEYS[2], KEYS[3]
local id, lease_ms, marker_ms = ARGV[1], tonumber(ARGV[2]), tonumber(ARGV[3])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local lease = redis.call('GET', owner)
local expires = lease and tonumber(string.match(lease, ':(.+)$'))
if expires and expires > now then
    if string.match(lease, '^([^:]+):') == id then
        return 0
    end
    return -1
end

local ready = redis.call('LINDEX', queue, 0)
if ready and tonumber(ready) > now then
    return math.ceil((tonumber(ready) - now) * 1000)
end
if not ready and redis.call('EXISTS', marker) == 1 then
    -- An empty legacy list can mean an untracked holder. During a rolling
    -- upgrade only the legacy marker's expiry may reinitialize that list.
    -- Legacy GETSET followed by a crash can leave a marker with no TTL.
    if redis.call('PTTL', marker) == -1 then
        redis.call('PEXPIRE', marker, marker_ms)
    end
    return math.max(redis.call('PTTL', marker), 1)
end

if ready then
    redis.call('LPOP', queue)
end
redis.call('SET', marker, '1', 'PX', marker_ms)
-- Keep expired ownership long enough to recognize a lost tracked permit
-- even when external waiters keep the legacy marker alive.
redis.call('SET', owner, id .. ':' .. string.format('%.6f', now + lease_ms / 1000),
           'PX', marker_ms * 2)
return 0
'''

_RELEASE_LEASE = '''
local queue, marker, owner = KEYS[1], KEYS[2], KEYS[3]
local lease = redis.call('GET', owner)
if not lease or string.match(lease, '^([^:]+):') ~= ARGV[1] then
    return 0
end
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
if tonumber(string.match(lease, ':(.+)$')) <= now then
    return 0
end
redis.call('SET', marker, '1', 'PX', ARGV[2])
redis.call('RPUSH', queue, string.format('%.6f', now + tonumber(ARGV[3])))
redis.call('PEXPIRE', queue, ARGV[2])
redis.call('DEL', owner)
return 1
'''


class DistributedLockingRateLimiter(LockingRateLimiter):
    """
    Allows you to run some code at specified rate and locking during operation.
    Usable only for high rates (> 1 Hz), because it blocks current thread.
    Requires Redis at least 2.6 (with Lua).
    """

    def __init__(self, max_rate_hz, name, timeout=60, redis_client=None, *,
                 permit_guard=None):
        self._max_rate = self._min_delay = 0
        super().__init__(max_rate_hz, name)
        self.timeout = timeout
        self._permit_guard = permit_guard
        if permit_guard is not None and (timeout is None or timeout <= 0):
            raise ValueError('Recoverable permits require a finite positive lease timeout')

        self._uses_default_client = redis_client is None
        if redis_client is None:
            redis_client = get_redis_connection()
        self._client = redis_client

    @property
    def max_rate_hz(self):
        return self._max_rate

    @max_rate_hz.setter
    def max_rate_hz(self, value):
        self._max_rate = value
        self._min_delay = 1.0 / float(value)

    @contextmanager
    def get_time_frame(self, key=None, max_wait=None):
        deadline = None if max_wait is None else time.monotonic() + max_wait
        lock_key = self._lock_key(key)
        if self._permit_guard is not None:
            with self._leased_time_frame(lock_key, deadline):
                yield
            return

        log.debug('Requesting %s time frame...', lock_key)

        exists_key = self._init_queue(lock_key)

        ready_time, raw_permit = self._acquire_permit(lock_key, deadline)

        # Set when the acquired permit is handed back, so finally does not issue a new one.
        permit_returned = False
        try:
            if ready_time:
                log.debug('Next free time frame will be at %s', ready_time)
            else:
                log.debug('Next free time frame is NOW')

            redis_time = self.get_current_redis_time()
            log.debug('Current redis time: %s', redis_time)

            delay = ready_time - redis_time
            if deadline is not None and max(0, delay) >= deadline - time.monotonic():
                # BLPOP and spacing share one budget. Return the original permit unused.
                self._client.lpush(lock_key, raw_permit)
                permit_returned = True
                raise RateLimitWaitTimeout('Rate-limit permit is not ready within the remaining wait')

            if delay > 0:
                log.debug('Rate limit hit! Sleeping for %s seconds', delay)
                time.sleep(delay)
            else:
                log.debug('Continue without delay')

            if deadline is not None and time.monotonic() >= deadline:
                self._client.lpush(lock_key, raw_permit)
                permit_returned = True
                raise RateLimitWaitTimeout('Rate-limit wait expired before the request started')

            log.debug('Running job in time frame %s...', lock_key)
            yield
        finally:
            if not permit_returned:
                self._release_permit(lock_key, exists_key)

    @contextmanager
    def _leased_time_frame(self, queue, deadline):
        keys = (queue, queue + ':exists', queue + ':owner')
        owner = uuid4().hex
        marker_ms = math.ceil(self.timeout * 1000)
        # Limit the in-process use of the permit to less than the legacy
        # marker's TTL, even if a legacy waiter rewrites that marker.
        hold_seconds = self.timeout * 0.8
        lease_ms = math.ceil(self.timeout * 0.9 * 1000)
        wait_until = time.monotonic() + self.timeout
        if deadline is not None:
            wait_until = min(wait_until, deadline)
        needs_release = False
        try:
            while True:
                started = time.monotonic()
                remaining = wait_until - started
                if remaining <= 0:
                    raise RateLimitWaitTimeout('Timed out waiting for a rate-limit permit')
                needs_release = True
                delay_ms = self._client.eval(
                    _ACQUIRE_LEASE, len(keys), *keys,
                    owner, lease_ms, marker_ms,
                )
                if delay_ms == 0:
                    break
                needs_release = False
                poll_delay = 0.25 if delay_ms < 0 else min(0.25, delay_ms / 1000)
                time.sleep(min(poll_delay, max(0, wait_until - time.monotonic())))

            now = time.monotonic()
            if now >= wait_until or now >= started + hold_seconds:
                raise RateLimitWaitTimeout('Rate-limit wait expired before the request started')
            with self._permit_guard(started + hold_seconds - now):
                yield
        finally:
            # Even an interrupted or lost acquisition response may have
            # committed in Redis. Releasing by owner is always safe to try.
            if needs_release:
                try:
                    self._client.eval(_RELEASE_LEASE, len(keys), *keys, owner, marker_ms, self._min_delay)
                except Exception:
                    # Preserve the VK result. An unreturned permit expires.
                    log.warning('Could not release the rate-limit permit', exc_info=True)

    def _lock_key(self, key):
        lock_key = f'lock:{self.name}:{key}' if key else f'lock:{self.name}'
        return django_cache.make_key(lock_key)

    def _init_queue(self, lock_key):
        exists_key = lock_key + ':exists'
        exists = self._client.getset(exists_key, 1)
        if self.timeout is not None:
            self._client.expire(exists_key, self.timeout)

        if exists is None:
            log.debug('Lock does not exist, initialize it')
            self._client.rpush(lock_key, 0)
        else:
            log.debug('Lock already exists, waiting for it')
        return exists_key

    def _acquire_permit(self, lock_key, deadline):
        blpop_timeout = self.timeout
        if deadline is not None:
            # Refuse a permit too far ahead before entering a blocking call.
            pending = self._client.lindex(lock_key, 0)
            wait_ahead = self._permit_delay(pending) if pending is not None else 0
            remaining = deadline - time.monotonic()
            if remaining <= 0 or wait_ahead >= remaining:
                raise RateLimitWaitTimeout('Rate-limit permit is not ready within the remaining wait')
            # BLPOP accepts fractional timeouts since Redis 6; round up for older servers.
            bounded_timeout = math.ceil(remaining)
            blpop_timeout = bounded_timeout if self.timeout is None else min(self.timeout, bounded_timeout)
            if blpop_timeout <= 0:
                raise RateLimitWaitTimeout('No time left to wait for a rate-limit permit')

        client = self._client
        if self._uses_default_client and blpop_timeout:
            client = get_blocking_redis_client(
                client.connection_pool, blpop_timeout
            )
        blpop_result = client.blpop(lock_key, blpop_timeout)
        if blpop_result is None:
            log.debug('Timeout hit')
            # Failing open creates an extra permit in finally and permanently
            # breaks serialization for every subsequent caller of this key.
            raise RateLimitWaitTimeout('Timed out waiting for a rate-limit permit')
        return float(blpop_result[1]), blpop_result[1]

    def _release_permit(self, lock_key, exists_key):
        log.debug('Job finished in time frame %s', lock_key)

        redis_time = self.get_current_redis_time()
        log.debug('Current redis time: %s', redis_time)

        ready_time = redis_time + self._min_delay
        log.debug('Next free time frame will be at %s', ready_time)

        self._client.set(exists_key, 1, ex=self.timeout)
        self._client.rpush(lock_key, str(ready_time))
        if self.timeout is not None:
            self._client.expire(lock_key, self.timeout)

    def _permit_delay(self, ready_time) -> float:
        return float(ready_time) - self.get_current_redis_time()

    def get_current_redis_time(self):
        return float('%d.%06d' % self._client.time())
