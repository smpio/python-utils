import logging
import contextlib
import datetime
from collections import defaultdict
from typing import Callable, Optional, Union

from django import db
from django.db import OperationalError, connection, transaction
from django.db.models import Max, Min, QuerySet
from django.utils import timezone

log = logging.getLogger(__name__)


def fix_long_connections():
    for conn in db.connections.all():
        conn.close_if_unusable_or_obsolete()


def retry_on_connection_close(max_tries=3):
    def wrapper(func):
        def wrapped(*args, **kwargs):
            tries_left = max_tries
            while True:
                try:
                    return func(*args, **kwargs)
                except db.InterfaceError as err:
                    tries_left -= 1
                    log.info('Connection error: %s. Closing broken connections and trying again (%d tries left)',
                             err, tries_left)
                    for conn in db.connections.all():
                        conn.close_if_unusable_or_obsolete()
                    if tries_left <= 0:
                        raise
        return wrapped
    return wrapper


@contextlib.contextmanager
def bulk_save(batch_size=None):
    to_create = defaultdict(list)
    to_update = defaultdict(list)

    def save(obj):
        if obj.pk is None:
            objs = to_create[obj._meta.model]
            objs.append(obj)
            if batch_size is not None and len(objs) >= batch_size:
                _bulk_create(obj._meta.model, objs)
                to_create[obj._meta.model] = []
        else:
            objs = to_update[obj._meta.model]
            objs.append(obj)
            if batch_size is not None and len(objs) >= batch_size:
                _bulk_update(obj._meta.model, objs)
                to_update[obj._meta.model] = []

    try:
        yield save
    finally:
        for model, objs in to_create.items():
            _bulk_create(model, objs)
        for model, objs in to_update.items():
            _bulk_update(model, objs)


def _bulk_create(model, objs):
    model.objects.bulk_create(objs)


def _bulk_update(model, objs):
    fields = [f.name for f in model._meta.fields if not f.primary_key]
    model.objects.bulk_update(objs, fields)


def estimate_count_by_max_pk(model_class):
    """Estimate the row count using the largest primary key."""
    # https://stackoverflow.com/questions/426731/min-max-vs-order-by-and-limit
    result = model_class.objects.filter().aggregate(max_id=Max('pk'))
    return result.get('max_id')


def queryset_varsize_chunks_unordered(qs, max_chunksize=1000):
    """
    Rather fast to iterate chunks if their size is not strictly defined.
    It allow us to not use sorting and limit by id.
    Otherwise very big id ranges with some table joins may lead to sequence scans instead using indexes.

    :param qs:
    :param max_chunksize:
    :return: iterate unordered chunks with 0...<max_chunksize> elements
    """
    qs = qs.order_by()
    id_range_data = qs.aggregate(pk_max=Max('pk'), pk_min=Min('pk'))
    max_id = id_range_data.get('pk_max') or 0
    min_id = id_range_data.get('pk_min') or 0
    for min_chunk_id in range(min_id, max_id, max_chunksize) or (min_id, ):
        max_chunk_id = min(min_chunk_id + max_chunksize, max_id)
        if min_chunk_id == max_chunk_id:
            yield qs.filter(pk=min_chunk_id)
        else:
            yield qs.filter(pk__gte=min_chunk_id, pk__lt=max_chunk_id)


def queryset_chunks(qs, chunksize=1000):
    qs = qs.order_by('pk')
    last_chunk = list(qs[:chunksize])

    while last_chunk:
        last_pk = last_chunk[-1].pk
        yield last_chunk
        last_chunk = list(qs.filter(pk__gt=last_pk)[:chunksize])


class _Range:
    def __init__(self, *values):
        if len(values) != 2:
            raise ValueError('Expected min and max values, got {}'.format(values))
        values = sorted(values)
        self.min = values[0]
        self.max = values[1]

    @property
    def middle(self):
        return int(.5 * (self.min + self.max))


def _ensure_aware(dt: datetime.datetime) -> datetime.datetime:
    if timezone.is_aware(dt):
        return dt
    return timezone.make_aware(dt, timezone=datetime.timezone.utc)


def binary_search_nearest_id(qs: QuerySet, created_at: datetime.datetime, created_at_attr: str = 'created_at') -> int:
    """
    Useful for very large tables with non-indexed created_at field.
    This will return primary key of the first object with the nearest value.

    WARNING: acceptable only if created_at is monotonically increasing by primary key.
    """
    qs = qs.only(*('id', created_at_attr))
    id_min_max_data = qs.aggregate(id_min=Min('id'), id_max=Max('id'))
    id_range = _Range(
        id_min_max_data.get('id_min', 0),
        id_min_max_data.get('id_max', 0),
    )

    created_at = _ensure_aware(created_at)

    if _ensure_aware(getattr(qs.get(id=id_range.min), created_at_attr)) >= created_at:
        return id_range.min
    if _ensure_aware(getattr(qs.get(id=id_range.max), created_at_attr)) <= created_at:
        return id_range.max

    obj_id = 0
    while len(qs.filter(id__gte=id_range.min, id__lte=id_range.max).only('id')[:2]) > 1:
        obj = qs.filter(id__gte=id_range.middle).earliest('id')
        obj_id = obj.id

        if _ensure_aware(getattr(obj, created_at_attr)) == created_at:
            break

        if (id_range.max - id_range.min) < 1000:
            filter_kwargs = {
                'id__gte': id_range.min,
                'id__lte': id_range.max,
                '{}__gte'.format(created_at_attr): created_at,
            }
            obj = qs.filter(**filter_kwargs).order_by(created_at_attr).only('id').first()
            if obj:
                obj_id = obj.id
            break

        if _ensure_aware(getattr(obj, created_at_attr)) < created_at:
            id_range.min = id_range.middle - 1
        else:
            id_range.max = id_range.middle + 1

    return obj_id


@contextlib.contextmanager
def db_statement_timeout(timeout_s: Union[float, int],
                         on_timeout: Optional[Callable[[], None]] = None,
                         on_success: Optional[Callable[[], None]] = None):
    timeout_ms = int(timeout_s * 1000)
    # Set the timeout in a db transaction to prevent it from affecting other transactions
    with transaction.atomic(savepoint=False), connection.cursor() as cursor:
        savepoint = transaction.savepoint_create()
        try:
            is_timeout = timeout_ms <= 0
            if is_timeout:
                yield is_timeout
                raise OperationalError
            # LOCAL affects only a current transaction
            cursor.execute(f'SET LOCAL statement_timeout TO {timeout_ms};')
            yield is_timeout
        except OperationalError:
            transaction.savepoint_rollback(savepoint)
            if on_timeout:
                on_timeout()
        else:
            transaction.savepoint_commit(savepoint)
            if on_success:
                on_success()
        finally:
            cursor.execute('SET LOCAL statement_timeout TO 0;')  # to default value
