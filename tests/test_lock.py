from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import patch

from utils.lock import get_lock_function


class LockFunctionTest(TestCase):
    def test_lock_options_pass_through_to_get_lock(self):
        billing_lock = get_lock_function(
            'account', default_timeout=10, name_separator='/', retry_times=3, retry_delay=120, reentrant=True,
        )
        with patch('utils.lock.get_lock', return_value=nullcontext(True)) as get_lock:
            with billing_lock(17) as acquired:
                self.assertTrue(acquired)
            get_lock.assert_called_once_with('account/17', timeout=10, retry_times=3, retry_delay=120,
                                             reentrant=True)

        with patch('utils.lock.get_lock', return_value=nullcontext(False)) as get_lock:
            with billing_lock(17, timeout=1.5, retry_times=2, retry_delay=0, reentrant=False) as acquired:
                self.assertFalse(acquired)
            get_lock.assert_called_once_with('account/17', timeout=1.5, retry_times=2, retry_delay=0,
                                             reentrant=False)
