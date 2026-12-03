"""Pack explicitly selected local resources into a portable HTML report."""
import base64
from html import escape
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit

RESOURCE_TYPES = {
    '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png',
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
    '.gif': 'image/gif', '.svg': 'image/svg+xml',
}
CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^\s)]+))\s*\)""", re.I)


def pack_report(source, report, selected, limit):
    """Embed only named files. No URL in the HTML can cause a filesystem read."""
    root = report.resolve().parent
    files = {}
    remaining = limit - len(source)
    for name in selected:
        path = root / Path(name)
        if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
            raise ValueError('Choose regular report resources inside the report folder.')
        mime = RESOURCE_TYPES.get(path.suffix.lower())
        if not mime:
            raise ValueError('Unsupported report resource: ' + path.name)
        key = path.relative_to(root).as_posix()
        if key in files:
            continue
        with path.open('rb') as stream:
            body = stream.read(remaining + 1)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError('The report and its resources exceed the file size limit.')
        files[key] = mime, body

    def resource(url, base, kind):
        parts = urlsplit(url)
        if parts.scheme or parts.netloc or not parts.path or parts.path.startswith('/'):
            return url
        key = posixpath.normpath(posixpath.join(base, unquote(parts.path)))
        if key not in files:
            raise ValueError('Missing report resource. Include it with --asset: ' + key)
        mime, body = files[key]
        if not mime.startswith(kind):
            raise ValueError('Unexpected resource type: ' + key)
        if mime == 'text/css':
            body = css(body.decode('utf-8'), posixpath.dirname(key)).encode()
        encoded = base64.b64encode(body).decode('ascii')
        return 'data:' + mime + ';base64,' + encoded + ('#' + parts.fragment if parts.fragment else '')

    def css(text, base):
        pieces = []
        pos = 0
        size = len(text)
        for match in CSS_URL.finditer(text):
            url = next(part for part in match.groups() if part is not None)
            value = resource(url, base, 'image/')
            if value == url:
                continue
            replacement = 'url("' + value + '")'
            size += len(replacement) - len(match[0])
            if size > limit:
                raise ValueError('The portable stylesheet exceeds the file size limit.')
            pieces.extend((text[pos:match.start()], replacement))
            pos = match.end()
        return ''.join([*pieces, text[pos:]])

    class Packer(HTMLParser):
        def handle_starttag(self, tag, attrs):
            values = dict(attrs)
            stylesheet = tag == 'link' and 'stylesheet' in (values.get('rel') or '').lower().split()
            key, kind = ('href', 'text/css') if stylesheet else ('src', {
                'img': 'image/', 'script': 'text/javascript',
            }.get(tag))
            if not kind or not values.get(key):
                return
            original = self.get_starttag_text()
            value = resource(values[key], '', kind)
            if value == values[key]:
                return
            rendered = ['<' + tag]
            for name, old in attrs:
                rendered.append(' ' + name)
                if old is not None:
                    rendered.append('="' + escape(value if name == key else old, quote=True) + '"')
            rendered.append('/>' if original.endswith('/>') else '>')
            replacement = ''.join(rendered)
            nonlocal size
            size += len(replacement.encode()) - len(original.encode())
            if size > limit:
                raise ValueError('The portable report exceeds the file size limit.')
            line, column = self.getpos()
            start = lines[line - 1] + column
            replacements.append((start, start + len(original), replacement))

    text = source.decode('utf-8')
    size = len(source)
    lines = [0] + [m.end() for m in re.finditer('\n', text)]
    replacements = []
    parser = Packer(convert_charrefs=False)
    parser.feed(text)
    parser.close()
    output = []
    pos = 0
    for start, end, replacement in replacements:
        output.extend((text[pos:start], replacement))
        pos = end
    output.append(text[pos:])
    return ''.join(output).encode()
