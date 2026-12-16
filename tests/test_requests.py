from unittest import TestCase
from requests.adapters import HTTPAdapter

from utils import requests


class FakeRequest(object):
    def __init__(self, method):
        self.method = method
        self.max_retries = 1


class SuperAdapterTestCase(TestCase):
    # TODO: use mock module here

    def setUp(self):
        self.calls = []

        self.childs = [
            HTTPAdapter(),
            HTTPAdapter(),
            HTTPAdapter(),
        ]

        self.s = requests.SuperAdapter(self.childs[0])
        self.s['ftp'] = self.childs[1]
        self.s['sftp'] = self.childs[2]

    def mock_method(self, name):
        setattr(self.childs[0], name, lambda *args, **kwargs: self.calls.append((self.childs[0],) + args))
        setattr(self.childs[1], name, lambda *args, **kwargs: self.calls.append((self.childs[1],) + args))
        setattr(self.childs[2], name, lambda *args, **kwargs: self.calls.append((self.childs[2],) + args))

    def test_send(self):
        """
        When calling send()
        It should call send() method of underlying adapters.
        """
        self.mock_method('send')

        request1 = FakeRequest(method='http')
        self.s.send(request1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[-1], (self.childs[0], request1))

        request2 = FakeRequest(method='ftp')
        self.s.send(request2)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1], (self.childs[1], request2))

        request3 = FakeRequest(method='sftp')
        self.s.send(request3)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[-1], (self.childs[2], request3))

    def test_close(self):
        """
        When calling close()
        It should call close() method of underlying adapters.
        """
        self.mock_method('close')
        self.s.close()
        self.assertEqual(len(self.calls), 3)
        closed = set([call[0] for call in self.calls])
        self.assertEqual(closed, set(self.childs))

    def test_max_retries(self):
        """
        When set max_retries
        It should set max_retries of underlying adapters.
        """
        self.s.max_retries = 5
        self.assertEqual(self.childs[0].max_retries, 5)
        self.assertEqual(self.childs[1].max_retries, 5)
        self.assertEqual(self.childs[2].max_retries, 5)


class RetryPolicyTestCase(TestCase):
    def test_reliable_session_only_retries_post_for_explicitly_safe_statuses(self):
        with requests.ReliableSession(status_safelist={429}) as session:
            adapter = session.get_adapter('https://example.test')
            self.assertTrue(adapter['GET'].max_retries.is_retry('GET', 503))
            self.assertFalse(adapter.default.max_retries.is_retry('POST', 503))
            self.assertIs(adapter.default.max_retries.read, False)
            self.assertTrue(adapter.default.max_retries.is_retry('POST', 429))

    def test_reckless_session_retries_post_on_server_error(self):
        with requests.RecklessSession() as session:
            adapter = session.get_adapter('https://example.test')
            self.assertTrue(adapter.max_retries.is_retry('POST', 503))
