from functools import lru_cache

from django.core.cache import cache as django_cache
from redis import ConnectionPool, Redis
from redis.backoff import NoBackoff
from redis.retry import Retry


def get_redis_connection() -> Redis:
    try:
        client = django_cache._cache.get_client(None, write=True)
    except (AttributeError, IndexError, KeyError) as e:
        raise ValueError('Unable to get Redis connection') from e
    assert isinstance(client, Redis), 'Redis is expected as default cache backend'
    return client


@lru_cache(maxsize=32)
def get_blocking_redis_client(pool: ConnectionPool,
                              wait_seconds: float) -> Redis:
    # Allow time to return the BLPOP result after the server-side wait.
    # A lost response may have already consumed the permit, so do not retry.
    options = dict(pool.connection_kwargs)
    options.pop('retry_on_timeout', None)
    options.pop('retry_on_error', None)
    options.update(
        socket_timeout=wait_seconds + 5,
        retry=Retry(NoBackoff(), 0),
    )
    blocking_pool = ConnectionPool(
        connection_class=pool.connection_class,
        max_connections=pool.max_connections,
        **options,
    )
    return Redis(connection_pool=blocking_pool)
