from requests import Session
from requests.adapters import BaseAdapter, HTTPAdapter
from urllib3 import Retry

from utils.collections import Everything, MinMaxSet


EVERYTHING = Everything()
HTTP_5XX = MinMaxSet(500, 599)

IDEMPOTENT_HTTP_METHODS = frozenset(['OPTIONS', 'GET', 'HEAD', 'PUT', 'DELETE'])


class SuperAdapter(BaseAdapter, dict):
    def __init__(self, default=None):
        self.default = default
        super().__init__()

    def close(self):
        for adapter in self.values():
            adapter.close()
        if self.default:
            self.default.close()

    def send(self, request, **kwargs):
        adapter = self.get(request.method, self.default)
        if adapter is None:
            raise Exception(f"No adapter for method {request.method} and no default adapter specified")
        return adapter.send(request, **kwargs)

    @property
    def max_retries(self):
        return self.default.max_retries

    @max_retries.setter
    def max_retries(self, value):
        self.default.max_retries = value
        for adapter in self.values():
            adapter.max_retries = value


class ReliableHTTPAdapter(HTTPAdapter):
    """
    Adapter that retries all requests.
    """

    def __init__(self, max_retries=3, read=None, allowed_methods=EVERYTHING,
                 status_forcelist=HTTP_5XX, **kwargs):
        """
        Constructs adapter that will retry request for every HTTP method in `allowed_methods` if server returned one
        of the statuses listed in `status_forcelist`. By default it also retries in case of read error. To disable it
        set `read` to False.
        """
        retry = Retry(max_retries,
                      read=read,
                      backoff_factor=1,
                      allowed_methods=allowed_methods,
                      status_forcelist=status_forcelist)
        super(ReliableHTTPAdapter, self).__init__(max_retries=retry, **kwargs)


class SafeReliableHTTPAdapter(SuperAdapter):
    """
    Adapter that retries idempotent[1] method requests.

    [1] http://restcookbook.com/HTTP%20Methods/idempotency/
    """

    def __init__(self, max_retries=3, status_safelist=frozenset(), **kwargs):
        """
        Constucts adapter that will follow `ReliableHTTPAdapter` retry algorithm for idempotent HTTP methods.
        If server returned status from `status_safelist` adapter will also retry request.
        In other cases it won't retry a request.
        """
        default = ReliableHTTPAdapter(max_retries=max_retries, read=False, status_forcelist=status_safelist, **kwargs)
        super().__init__(default)

        reliable = ReliableHTTPAdapter(max_retries=max_retries, **kwargs)
        for method in IDEMPOTENT_HTTP_METHODS:
            self[method] = reliable


class RecklessSession(Session):
    """
    Session with `ReliableHTTPAdapter`.
    Use when you are sure that all HTTP calls are safe to retry.
    """

    def __init__(self, **kwargs):
        super(RecklessSession, self).__init__()
        self.mount('http://', ReliableHTTPAdapter(**kwargs))
        self.mount('https://', ReliableHTTPAdapter(**kwargs))


class ReliableSession(Session):
    """
    Session with `SafeReliableHTTPAdapter`.
    Use when indempotent HTTP calls are safe to retry. And others are not.
    """

    def __init__(self, **kwargs):
        super(ReliableSession, self).__init__()
        self.mount('http://', SafeReliableHTTPAdapter(**kwargs))
        self.mount('https://', SafeReliableHTTPAdapter(**kwargs))
