from collections.abc import Hashable
import inspect
import threading

from django.conf import settings
from django.utils.module_loading import import_string

_REQUEST_LOCMEM_CACHE_ATTR_NAME = 'per_request_locmem_cache'
_THREAD_DATA = threading.local()
_IS_MIDDLEWARE_INSTALLED = None


def _ensure_middleware_installed():
    global _IS_MIDDLEWARE_INSTALLED

    if _IS_MIDDLEWARE_INSTALLED is not None:
        return _IS_MIDDLEWARE_INSTALLED

    # must be True if middleware is listed in settings.MIDDLEWARE
    # but not called just because the current process is celery or management command
    for middleware_path in settings.MIDDLEWARE:
        mw_class = import_string(middleware_path)
        if issubclass(mw_class, PerRequestLocMemCacheMiddleware):
            _IS_MIDDLEWARE_INSTALLED = True
            break
    else:
        _IS_MIDDLEWARE_INSTALLED = False

    return _IS_MIDDLEWARE_INSTALLED


def _get_per_request_cache():
    assert _ensure_middleware_installed(), \
        '{} is not listed in MIDDLEWARE'.format(PerRequestLocMemCacheMiddleware.__name__)
    return getattr(_THREAD_DATA, _REQUEST_LOCMEM_CACHE_ATTR_NAME, None)


class PerRequestLocMemCacheMiddleware(object):
    """
    Simple and fast single thread memory cache which will be alive during request handling lifecycle
    and then utilized.

    Designed be used in cases when optimizing means refactoring, spaghetti dependencies,
    underlying conventions about queryset prefetched attributes or "black magic" attributes.

    Useful for requests handling optimization i.e. through memoized functions
    i.e. for billing related data which must be updated immediately
    but is constant during the single request and should be checked several times during the single request.
    """
    # we can use simple dict instead of LocMemCache because of Django handles requests in a single thread
    _cache_cls = dict

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        setattr(_THREAD_DATA, _REQUEST_LOCMEM_CACHE_ATTR_NAME, self._cache_cls())
        try:
            response = self.get_response(request)
            return response
        finally:
            # must be done by framework using .process_exception(), but
            # also make it here for safety
            self._cache_clear()

    def process_exception(self, request, exception):
        self._cache_clear()

    @staticmethod
    def _cache_clear():
        locmem_cache = _get_per_request_cache()
        if locmem_cache is None:
            return
        locmem_cache.clear()
        delattr(_THREAD_DATA, _REQUEST_LOCMEM_CACHE_ATTR_NAME)


class _MemoizedPerRequest(object):
    class _CatchedException(object):
        def __init__(self, exc):
            self.exc = exc

    def __init__(self, arg_serializers_map=None):
        arg_serializers_map = arg_serializers_map or {}
        if not isinstance(arg_serializers_map, dict):
            raise TypeError('Expected dict, got {}'.format(type(arg_serializers_map).__name__))
        self._arg_serializers_map = arg_serializers_map

    def __call__(self, func):
        def wrapped(*args, **kwargs):
            self._cache = _get_per_request_cache()
            if self._cache is None:
                return func(*args, **kwargs)
            cache_key = self._get_func_params_signature(func, args, kwargs)
            if cache_key in self._cache:
                result = self._cache[cache_key]
                if isinstance(result, self._CatchedException):
                    raise result.exc
                return result

            # noinspection PyBroadException
            try:
                result = func(*args, **kwargs)
            except Exception as exc:
                result = self._CatchedException(exc)
                self._cache[cache_key] = result
                raise exc
            else:
                self._cache[cache_key] = result
                return result

        wrapped.__doc__ = func.__doc__
        return wrapped

    def _get_func_params_signature(self, func, args, kwargs):
        signature_template = [func, ]
        kwargs_united = self._map_args_to_kwargs(func, args, kwargs)
        for name, value in kwargs_united.items():
            value_serializer = self._arg_serializers_map.get(name)
            if value_serializer:
                value = value_serializer(value)
            if not isinstance(value, Hashable):
                raise ValueError('Param "{}" value is not hashable: {}'.format(name, value))
            signature_template.append((name, value))
        signature = tuple(signature_template)
        return signature

    @staticmethod
    def _map_args_to_kwargs(func, args, kwargs):
        signature = inspect.signature(func)
        kwargs = signature.bind(*args, **kwargs).arguments
        return kwargs


memoized_per_request = _MemoizedPerRequest
