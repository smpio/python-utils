import unittest
from unittest.mock import patch

from redis import Redis

from utils.lock import DistributedLockingRateLimiter


class BlockingRedisTests(unittest.TestCase):
    def test_blpop_timeout_leaves_the_shared_pool_unchanged(self):
        cache_client = Redis(socket_timeout=5, db=4)
        with (
            patch('utils.lock.get_redis_connection',
                  return_value=cache_client),
            patch.object(Redis, 'blpop', autospec=True,
                         return_value=('queue', b'100')) as pop,
        ):
            limiter = DistributedLockingRateLimiter(3, 'test')
            permit = limiter._acquire_permit('queue', None)
            self.assertEqual(permit, (100.0, b'100'))

        blocking_client, key, timeout = pop.call_args.args
        self.assertEqual((key, timeout), ('queue', 60))
        shared_pool = cache_client.connection_pool
        self.assertIsNot(blocking_client.connection_pool, shared_pool)
        options = blocking_client.connection_pool.connection_kwargs
        self.assertGreater(options['socket_timeout'], timeout)
        self.assertEqual(options['db'], 4)
        self.assertEqual(options['retry'].get_retries(), 0)
        self.assertEqual(shared_pool.connection_kwargs['socket_timeout'], 5)
