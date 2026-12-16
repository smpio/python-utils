from django.conf import settings
from django.views.decorators.cache import cache_control
from django.views.decorators.http import etag


def http_cache_forever(build_id):
    def decorator(view):
        view = etag(lambda *a: build_id)(view)
        if not settings.DEBUG:
            # See
            # http://stackoverflow.com/questions/2970938/ideal-http-cache-control-headers-for-different-types-of-resources
            one_year = 31556926
            view = cache_control(max_age=one_year)(view)
        return view
    return decorator
