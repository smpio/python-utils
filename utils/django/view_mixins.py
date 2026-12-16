from contextlib import contextmanager

from django.http import Http404

from utils.lock import get_lock


class PreDispatchLockedMixin:
    """
    NOTE:
        This mixin should be somewhere at right side from the the LoginRequiredMixin
    """
    lock_timeout = 180
    lock_prefix = 'utils'

    @classmethod
    @contextmanager
    def get_lock(cls, request):
        user_pk = request.user.id
        if user_pk is None:
            yield True  # everytime unlocked
        else:
            with get_lock(f'{cls.lock_prefix}:user_view_lock:{cls.__name__}:{user_pk}',
                          timeout=cls.lock_timeout) as lock:
                yield lock

    def dispatch(self, request, *args, **kwargs):
        with self.get_lock(request) as lock:
            if not lock:
                raise Http404("View already locked for user")
            response = self.pre_dispatch_locked(request, *args, **kwargs)
            if response is not None:
                return response
            return super().dispatch(request, *args, **kwargs)

    def pre_dispatch_locked(self, request, *args, **kwargs):
        raise NotImplementedError('pre_dispatch_locked is not implemented in the view')
