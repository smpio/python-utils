import os
import select
import signal
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import nullcontext
from unittest.mock import patch
from uuid import uuid4

from redis import Redis

from utils.lock import DistributedLockingRateLimiter, RateLimitWaitTimeout


REDIS_URL = os.environ.get('SMP_TEST_REDIS_URL')


def limiter(name, redis, *, legacy=False, timeout=1):
    return DistributedLockingRateLimiter(
        3, name, timeout=timeout, redis_client=redis, permit_guard=None if legacy else nullcontext,
    )


def hold_in_worker(name):
    from django.conf import settings
    if not settings.configured:
        settings.configure()
    redis = Redis.from_url(REDIS_URL)
    with limiter(name, redis).get_time_frame():
        print('acquired', flush=True)
        signal.pause()


def make_request_in_worker(name, legacy):
    from django.conf import settings
    settings.configure()
    redis = Redis.from_url(REDIS_URL)
    active = name + ':test-active'
    events = name + ':test-events'
    with limiter(name, redis, legacy=legacy, timeout=3).get_time_frame():
        try:
            if redis.incr(active) != 1:
                raise RuntimeError('Two workers held the permit')
            seconds, micros = redis.time()
            redis.rpush(events, seconds + micros / 1e6)
            time.sleep(0.06)
        finally:
            redis.decr(active)


@unittest.skipUnless(REDIS_URL, 'Set SMP_TEST_REDIS_URL to an isolated real Redis instance')
class RedisPermitTests(unittest.TestCase):
    def setUp(self):
        from django.conf import settings
        if not settings.configured:
            settings.configure()
        self.redis = Redis.from_url(REDIS_URL)
        self.name = f'test-permit-{uuid4().hex}'
        self.new = limiter(self.name, self.redis)
        self.old = limiter(self.name, self.redis, legacy=True)
        self.queue = self.new._lock_key(None)
        self.addCleanup(self.redis.close)
        self.addCleanup(self.redis.delete, self.queue, self.queue + ':exists', self.queue + ':owner')

    def test_worker_killed_after_acquiring_permit(self):
        worker = subprocess.Popen(
            [sys.executable, __file__, self.name],
            stdout=subprocess.PIPE,
            text=True,
        )
        with worker:
            try:
                self.assertTrue(select.select([worker.stdout], [], [], 5)[0])
                self.assertEqual('acquired', worker.stdout.readline().strip())
                self.assertEqual(0, self.redis.llen(self.queue))
                self.assertTrue(self.redis.exists(self.queue + ':owner'))
            finally:
                worker.kill()
                worker.wait(timeout=5)
        self.assertEqual(-signal.SIGKILL, worker.returncode)
        with self.assertRaises(RateLimitWaitTimeout), self.new.get_time_frame(max_wait=0.1):
            self.fail('Another worker got a permit before the old marker expired')
        # Ordinary contenders keep arriving. They must not extend the marker.
        expires = time.monotonic() + 2
        while True:
            try:
                with self.new.get_time_frame(max_wait=0.2):
                    self.assertEqual(0, self.redis.llen(self.queue))
                break
            except RateLimitWaitTimeout:
                self.assertLess(time.monotonic(), expires, 'Lost permit never recovered')
        self.assertEqual(1, self.redis.llen(self.queue))

    def test_mixed_versions_share_one_permit_and_one_rate(self):
        def enter(current):
            with current.get_time_frame():
                self.assertEqual(0, self.redis.llen(self.queue))
                return time.monotonic()

        with ThreadPoolExecutor(max_workers=1) as pool:
            for holder, contender in ((self.new, self.old), (self.old, self.new)):
                with holder.get_time_frame():
                    waiting = pool.submit(enter, contender)
                    with self.assertRaises(FutureTimeout):
                        waiting.result(timeout=0.1)
                    release_started = time.monotonic()
                self.assertGreaterEqual(waiting.result(timeout=3) - release_started, 0.30)
                self.assertEqual(1, self.redis.llen(self.queue))

    def test_mixed_processes_do_not_double_the_rate(self):
        events = self.name + ':test-events'
        self.addCleanup(self.redis.delete, self.name + ':test-active', events)
        workers = [
            subprocess.Popen([sys.executable, __file__, self.name, implementation])
            for implementation in ('legacy', 'lease', 'legacy', 'lease')
        ]
        try:
            for worker in workers:
                self.assertEqual(0, worker.wait(timeout=8))
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait(timeout=5)
        starts = list(map(float, self.redis.lrange(events, 0, -1)))
        self.assertEqual(4, len(starts))
        for earlier, later in zip(starts, starts[1:]):
            self.assertGreaterEqual(later - earlier, 1 / 3)
        self.assertEqual(1, self.redis.llen(self.queue))

    def test_release_when_redis_processed_acquire_but_reply_was_lost(self):
        run_script = self.redis.eval

        def lose_acquire_reply(script, *args):
            result = run_script(script, *args)
            if 'LINDEX' in script:
                raise ConnectionError('Acquisition reply lost')
            return result

        with patch.object(self.redis, 'eval', side_effect=lose_acquire_reply):
            with self.assertRaises(ConnectionError), self.new.get_time_frame():
                self.fail('An unconfirmed permit must not start a request')
        self.assertEqual(1, self.redis.llen(self.queue))
        self.assertFalse(self.redis.exists(self.queue + ':owner'))

    def test_incomplete_legacy_initialization_gets_a_ttl(self):
        marker = self.queue + ':exists'
        self.redis.set(marker, 1)
        with self.assertRaises(RateLimitWaitTimeout), self.new.get_time_frame(max_wait=0.1):
            self.fail('An incomplete legacy initialization needs time to drain')
        first_ttl = self.redis.pttl(marker)
        self.assertGreater(first_ttl, 0)
        with self.assertRaises(RateLimitWaitTimeout), self.new.get_time_frame(max_wait=0.1):
            self.fail('An incomplete legacy initialization needs time to drain')
        self.assertLess(self.redis.pttl(marker), first_ttl)
        time.sleep(self.redis.pttl(marker) / 1000 + 0.02)
        with self.new.get_time_frame():
            self.assertEqual(0, self.redis.llen(self.queue))
        self.assertEqual(1, self.redis.llen(self.queue))

    def test_expired_owner_cannot_publish_a_second_permit(self):
        from utils.lock import _ACQUIRE_LEASE, _RELEASE_LEASE
        keys = (self.queue, self.queue + ':exists', self.queue + ':owner')
        self.assertEqual(0, self.redis.eval(_ACQUIRE_LEASE, 3, *keys, 'old', 15, 20))
        time.sleep(0.06)
        self.assertEqual(0, self.redis.eval(_ACQUIRE_LEASE, 3, *keys, 'new', 900, 1000))
        self.assertEqual(0, self.redis.eval(_RELEASE_LEASE, 3, *keys, 'old', 1000, 0.3))
        self.assertEqual(0, self.redis.llen(self.queue))
        self.assertEqual(1, self.redis.eval(_RELEASE_LEASE, 3, *keys, 'new', 1000, 0.3))
        self.assertEqual(1, self.redis.llen(self.queue))


if __name__ == '__main__':
    if len(sys.argv) == 2:
        hold_in_worker(sys.argv[1])
    else:
        make_request_in_worker(sys.argv[1], sys.argv[2] == 'legacy')
