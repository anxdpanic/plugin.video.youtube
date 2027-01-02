# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Video and thumbnails through the proxy.

InputStream Adaptive fetches video itself and Kodi loads images itself, and both only know Kodi's
system-wide proxy, but they reach localhost directly. So with a proxy set, they're pointed at the
service's /relay/ addresses instead of YouTube's, and the service fetches each request through the proxy
and streams it back: byte ranges pass through untouched, redirects are followed here, and HLS playlists
are rewritten on the way so their variants and segments come back through the relay too.

Video goes this way when "Send video through the proxy" is on; thumbnails, channel pictures and banners
whenever there's a proxy. Kodi caches each image under its relay address, so it's fetched once.

Connections to the video hosts are kept open and reused: the player asks for many byte ranges per
video, and a new proxy handshake and TLS for each would slow starting and seeking."""
import base64
import http.client
import ipaddress
import re
import threading
import urllib.parse
from xml.sax.saxutils import escape, unescape

import xbmcgui

from . import http as yt_http
from . import kodi, proxy

PREFIX = '/relay/'
CHUNK = 64 * 1024
TIMEOUT = 20
MAX_REDIRECTS = 5
MAX_REDIRECT_DRAIN_BYTES = 64 * 1024
MAX_PLAYLIST_BYTES = 8 * 1024 * 1024
IDLE_PER_HOST = 4  # connections kept open per video host
FORWARDED = ('Range', 'User-Agent')  # from the player to YouTube
RETURNED = ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges')  # from YouTube to the player

# YouTube's image hosts: i.ytimg.com (video pictures), yt3.ggpht.com and yt3.googleusercontent.com
# (channel pictures and banners). Only YouTube's numbered yt hosts of googleusercontent.com, which also
# serves other Google products' user files.
_IMAGE_HOST = re.compile(r'(^|\.)(ytimg|ggpht)\.com$|^yt\d\.googleusercontent\.com$')
_BASE_URL = re.compile(r'<BaseURL>([^<]+)</BaseURL>')
_URI_ATTRIBUTE = re.compile(r'URI="([^"]+)"')


def enabled():
    """True when video should go through the proxy."""
    return proxy.configured() is not None and kodi.setting_bool('proxy_video')


def url(upstream, port, video_id=None):
    """The relay address for a YouTube address. `video_id` goes in the query, so the playing file names
    the video (playback and history find the video that way)."""
    token = base64.urlsafe_b64encode(upstream.encode('utf-8')).decode('ascii').rstrip('=')
    return 'http://127.0.0.1:%s%s%s%s' % (port, PREFIX, token, '?v=' + video_id if video_id else '')


def upstream_of(path):
    """The YouTube address a relay path stands for, or None when it isn't one or isn't a Google host (so
    the relay can't be used as an open proxy)."""
    if not path.startswith(PREFIX):
        return None
    token = path[len(PREFIX):].split('?', 1)[0]
    try:
        upstream = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)).decode('utf-8')
    except (ValueError, UnicodeDecodeError):
        return None
    return upstream if yt_http.allowed(upstream) or _is_image(upstream) else None


def _is_image(address):
    if not isinstance(address, str) or '\r' in address or '\n' in address:
        return False
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != 'https':
        return False
    if parts.username is not None or parts.password is not None:
        return False
    try:
        port = parts.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False
    host = (parts.hostname or '').rstrip('.').lower()
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return False
    return bool(_IMAGE_HOST.search(host))


def image(address, port):
    """An image's relay address when it's one of YouTube's; anything else (the add-on's own icons,
    Kodi's default ones) unchanged."""
    if address.startswith('//'):
        address = 'https:' + address
    return url(address, port) if _is_image(address) else address


def set_art(li, art):
    """li.setArt(art), with YouTube's images fetched through the proxy when there is one."""
    port = xbmcgui.Window(10000).getProperty(yt_http.PORT_PROPERTY) if proxy.configured() else ''
    if port:
        art = {kind: image(address, port) if address else address for kind, address in art.items()}
    li.setArt(art)


def rewrite_mpd(manifest, port):
    """The DASH manifest with YouTube's stream addresses pointed at the relay. Local addresses (the
    subtitles the service already serves) are left alone."""
    def relayed(match):
        address = unescape(match.group(1))
        if not yt_http.allowed(address):
            return match.group(0)
        return '<BaseURL>%s</BaseURL>' % escape(url(address, port))
    return _BASE_URL.sub(relayed, manifest)


def rewrite_playlist(playlist, base_url, port):
    """An HLS playlist with every address (variant and segment lines, and URI="..." in tags such as the
    audio renditions and init segments) made absolute and pointed at the relay."""
    def relayed(address):
        absolute = urllib.parse.urljoin(base_url, address)
        return url(absolute, port) if yt_http.allowed(absolute) else absolute

    lines = []
    for line in playlist.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith('#'):
            lines.append(relayed(stripped))
        else:
            lines.append(_URI_ATTRIBUTE.sub(lambda m: 'URI="%s"' % relayed(m.group(1)), line))
    return '\n'.join(lines) + '\n'


class _Pool:
    """Open connections to the video hosts through the proxy, by (proxy, host)."""

    def __init__(self):
        self._idle = {}
        self._lock = threading.Lock()

    def take(self, key):
        with self._lock:
            idle = self._idle.get(key)
            if idle:
                return idle.pop()
        configured, host = key
        return proxy.https_connection(configured, host, timeout=TIMEOUT)

    def give_back(self, key, connection):
        with self._lock:
            idle = self._idle.setdefault(key, [])
            if len(idle) < IDLE_PER_HOST:
                idle.append(connection)
                return
        connection.close()

    def close_all(self):
        with self._lock:
            connections = [conn for idle in self._idle.values() for conn in idle]
            self._idle.clear()
        for connection in connections:
            try:
                connection.close()
            except OSError:
                pass


_pool = _Pool()


def close_pool():
    """Close all idle pooled relay connections (called on service shutdown)."""
    _pool.close_all()


def _send(configured, method, upstream, headers):
    """(key, connection, response) for one request, following redirects. A kept connection YouTube has
    closed meanwhile is retried once on a fresh one."""
    allow_image = _is_image(upstream)
    for _ in range(MAX_REDIRECTS + 1):
        parts = urllib.parse.urlsplit(upstream)
        key = (configured, parts.hostname)
        target = parts.path + ('?' + parts.query if parts.query else '')
        for attempt in (1, 2):
            connection = _pool.take(key)
            try:
                connection.request(method, target, headers=headers)
                response = connection.getresponse()
                break
            except (OSError, http.client.HTTPException):
                connection.close()
                if attempt == 2:
                    raise
        location = response.getheader('Location')
        if response.status in (301, 302, 303, 307, 308) and location:
            drained = response.read(MAX_REDIRECT_DRAIN_BYTES + 1)
            if len(drained) > MAX_REDIRECT_DRAIN_BYTES:
                connection.close()
            else:
                _pool.give_back(key, connection)
            upstream = urllib.parse.urljoin(upstream, location)
            if not (yt_http.allowed(upstream) or (allow_image and _is_image(upstream))):
                raise http.client.HTTPException('redirected off Google: %s' % upstream.split('?')[0])
            continue
        return key, connection, response, upstream
    raise http.client.HTTPException('too many redirects')


def serve(handler, method='GET'):
    """Answer a player's request for a /relay/ address on the service's HTTP handler."""
    upstream = upstream_of(handler.path)
    configured = proxy.configured()
    if upstream is None or configured is None:
        handler.send_error(404)
        return
    headers = {name: handler.headers[name] for name in FORWARDED if handler.headers.get(name)}
    try:
        key, connection, response, final = _send(configured, method, upstream, headers)
    except (OSError, http.client.HTTPException) as exc:
        kodi.log('relay failed for %s: %s' % (upstream.split('?')[0], exc))
        handler.send_error(502)
        return
    port = handler.server.server_address[1]
    if _is_playlist(response, final):
        if _send_playlist(handler, response, final, port):
            _pool.give_back(key, connection)
        else:
            connection.close()
    elif _stream(handler, response, method):
        _pool.give_back(key, connection)
    else:
        connection.close()


def _is_playlist(response, address):
    content_type = (response.getheader('Content-Type') or '').lower()
    return 'mpegurl' in content_type or urllib.parse.urlsplit(address).path.endswith('.m3u8')


def _send_playlist(handler, response, address, port):
    """A playlist is bounded (<= 8 MiB): read it, point its addresses at the relay, send it on."""
    raw = response.read(MAX_PLAYLIST_BYTES + 1)
    if len(raw) > MAX_PLAYLIST_BYTES:
        kodi.log('relay rejected oversized playlist (>%d bytes) for %s' % (MAX_PLAYLIST_BYTES, address.split('?')[0]))
        handler.send_error(502)
        return False
    body = rewrite_playlist(raw.decode('utf-8', 'replace'), address, port).encode('utf-8')
    handler.send_response(response.status)
    handler.send_header('Content-Type', response.getheader('Content-Type') or 'application/vnd.apple.mpegurl')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return True


def _stream(handler, response, method):
    """Copy YouTube's answer to the player as it arrives. True when it was read to the end, so the
    connection can be reused; False when the player hung up first (a seek drops the rest of a range)."""
    handler.send_response(response.status)
    for name in RETURNED:
        value = response.getheader(name)
        if value:
            handler.send_header(name, value)
    handler.end_headers()
    if method == 'HEAD':
        response.read()
        return True
    try:
        while True:
            chunk = response.read(CHUNK)
            if not chunk:
                return True
            handler.wfile.write(chunk)
    except (OSError, http.client.HTTPException):
        return False
