from unittest import TestCase

from utils.collections import Everything, MinMaxSet


class EverythingTestCase(TestCase):
    def test_contains(self):
        e = Everything()
        self.assertIn('item', e)
        self.assertIn(123, e)
        self.assertIn(None, e)


class MinMaxSetTestCase(TestCase):
    def test_contains(self):
        s = MinMaxSet(10, 20)
        self.assertIn(10, s)
        self.assertIn(15, s)
        self.assertIn(20, s)

    def test_not_contains(self):
        s = MinMaxSet(10, 20)
        self.assertNotIn(-15, s)
        self.assertNotIn(5, s)
        self.assertNotIn(25, s)
