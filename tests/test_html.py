from unittest import TestCase

from utils.html import links_add_target_blank


class LinkTargetTestCase(TestCase):
    def test_only_links_with_authority_get_a_target(self):
        html = '<a href="//host/path">external</a> <a href="/path">local</a> <a href="mailto:a@host">email</a>'
        expected = (
            '<a href="//host/path" target="_blank">external</a> '
            '<a href="/path">local</a> <a href="mailto:a@host">email</a>'
        )
        self.assertEqual(links_add_target_blank(html), expected)
