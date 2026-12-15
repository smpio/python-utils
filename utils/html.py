import re
import urllib.parse
import html.entities
from html.parser import HTMLParser
from xml.sax.saxutils import escape

from .url import is_absolute

a_re = re.compile(r'(<a\s+(?:[^>]*?\s+)?href=")([^"]*)(")')
img_re = re.compile(r'(<img\s+(?:[^>]*?\s+)?src=")([^"]*)(")')


def links_make_absolute(html, baseurl):
    def repl(m):
        return m.group(1) + urllib.parse.urljoin(baseurl, m.group(2)) + m.group(3)

    for url_re in (a_re, img_re):
        html = url_re.sub(repl, html)

    return html


def links_add_target_blank(html):
    def repl(m):
        if is_absolute(m.group(2)):
            return m.group(0) + ' target="_blank"'
        else:
            return m.group(0)
    return a_re.sub(repl, html)


def links_add_param(html, param):
    def repl(m):
        url = m.group(2)
        parsed = urllib.parse.urlsplit(url)
        if parsed.query:
            url += '&' + param
        else:
            url += '?' + param
        return m.group(1) + url + m.group(3)

    return a_re.sub(repl, html)


def html2text(html, ignore_links=False, ignore_images=False, bodywidth=0, escape_snob=True):
    from html2text import HTML2Text

    h = HTML2Text(bodywidth=bodywidth)
    h.ignore_links = ignore_links
    h.ignore_images = ignore_images
    h.escape_snob = escape_snob
    return h.handle(html)


class _SanitizeHTMLParser(HTMLParser):
    linebreak_tags = {'br', }
    separate_line_tags = {'li', 'p', 'div', }

    def __init__(self, valid_tags=None, entity_to_numeric=False):
        HTMLParser.__init__(self)
        self.sanitized_html = ''
        self.valid_tags = valid_tags
        self.entity_to_numeric = entity_to_numeric
        self.linebreak_invalid_tags = self.linebreak_tags.difference(
            self.valid_tags if self.valid_tags is not None else self.linebreak_tags)
        self.separate_line_invalid_tags = self.separate_line_tags.difference(
            self.valid_tags if self.valid_tags is not None else self.separate_line_tags)

    @staticmethod
    def _name2codepoint(name):
        code = html.entities.name2codepoint.get(name, html.entities.name2codepoint.get(name.capitalize()))
        return '&#{};'.format(code if code else f'&{name};')

    def reset(self):
        HTMLParser.reset(self)
        self.sanitized_html = ''

    def handle_starttag(self, tag, attrs):
        if self.valid_tags is None or tag in self.valid_tags:
            attrs = ' '.join(f'{name}="{value}"' for name, value in attrs)
            self.sanitized_html += f'<{tag} {attrs}>'

    def handle_endtag(self, tag):
        if self.valid_tags is None or tag in self.valid_tags:
            self.sanitized_html += f'</{tag}>'

    def handle_data(self, data):
        data = escape(data)
        if self.lasttag in self.separate_line_invalid_tags:
            data = f'\n{data}\n'
        elif self.lasttag in self.linebreak_invalid_tags:
            data = '\n' + data
        self.sanitized_html += data

    def handle_comment(self, data):
        pass

    def handle_entityref(self, name):
        if self.entity_to_numeric:
            entity = self._name2codepoint(name)
        else:
            entity = f'&{name};'
        self.sanitized_html += entity

    def handle_charref(self, name):
        entity = f'&#{name};'
        self.sanitized_html += entity

    def handle_decl(self, data):
        pass


def sanitize_html(html, valid_tags=None, entity_to_numeric=False):
    """Filter markup for text formatting. Unsafe attributes are preserved."""
    html = re.sub(r'\s+', ' ', html)
    parser = _SanitizeHTMLParser(valid_tags=valid_tags, entity_to_numeric=entity_to_numeric)
    parser.feed(html)
    parser.close()
    stripped_html = re.sub(r'\s+', lambda m: '\n' if '\n' in m.group() else ' ', parser.sanitized_html).strip()
    return stripped_html
