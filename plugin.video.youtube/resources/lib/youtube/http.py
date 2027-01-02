# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Minimal HTTP client on urllib (no third-party modules on stock Kodi).

Every request goes through request(), which hands it to the one request broker (see broker.py):
directly inside the background service, over the service's local HTTP server from a listing, and only
when the service isn't running is it sent from here, paced through a property all processes share.
"""
import base64
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import xbmcgui

from . import broker, kodi, proxy

FOREGROUND, BACKGROUND = broker.FOREGROUND, broker.BACKGROUND
PORT_PROPERTY = 'youtube.port'
SERVICE_TIMEOUT = 180  # a listing's request may wait out a hold on the host, then run
PACE_PROPERTY = 'youtube.next_request'  # fallback pacing when the service isn't running
MAX_DECOMPRESSED_BYTES = 32 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({'127.0.0.1', '::1', 'localhost'})
_SENSITIVE_REDIRECT_HEADERS = frozenset({'authorization', 'cookie', 'proxy-authorization', 'x-goog-visitor-id'})
_GOOGLE_ALLOWED_REDIRECT_DOMAINS = (
    'youtube.com', 'googleapis.com', 'google.com', 'googlevideo.com',
    'ytimg.com', 'ggpht.com', 'googleusercontent.com',
)

_broker = None  # set in the service process, whose own requests go straight onto the queue
_pace_lock = threading.Lock()
_HTTPS_OPENER = None
_LOOPBACK_OPENER = None


def _matched_allowed_domain(host):
    """Return the matching Google allowed domain suffix for host, or '' if not listed.

    Avoids naive last-2-label ccTLD collisions (e.g. a.co.uk vs b.co.uk sharing 'co.uk')."""
    cleaned = host.rstrip('.').lower()
    if not cleaned:
        return ''
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    else:
        return ''
    for domain in _GOOGLE_ALLOWED_REDIRECT_DOMAINS:
        if cleaned == domain or cleaned.endswith('.' + domain):
            return domain
    return ''


class _LoopbackHTTPHandler(urllib.request.HTTPHandler):
    """HTTPHandler restricted to loopback http:// URLs without embedded credentials."""

    def http_open(self, req):
        url = req.full_url
        if '\r' in url or '\n' in url:
            raise urllib.error.URLError('refused loopback request containing control characters')
        parts = urllib.parse.urlsplit(url)
        try:
            _ = parts.port
        except ValueError as exc:
            raise urllib.error.URLError('refused loopback request with invalid port') from exc
        host = (parts.hostname or '').lower()
        if (parts.scheme != 'http' or parts.username is not None or parts.password is not None
                or host not in _LOOPBACK_HOSTS):
            raise urllib.error.URLError('refused non-loopback HTTP request: %s://%s' % (parts.scheme, host))
        return super().http_open(req)


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTPRedirectHandler enforcing HTTPS:443, global destinations, and cross-domain header stripping."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not isinstance(newurl, str) or '\r' in newurl or '\n' in newurl:
            raise urllib.error.URLError('refused redirect URL containing control characters')
        new_parts = urllib.parse.urlsplit(newurl)
        if new_parts.scheme != 'https':
            raise urllib.error.URLError('refused non-HTTPS redirect scheme: %s' % new_parts.scheme)
        if new_parts.username is not None or new_parts.password is not None:
            raise urllib.error.URLError('refused redirect URL containing credentials')
        try:
            port = new_parts.port
        except ValueError as exc:
            raise urllib.error.URLError('refused redirect URL with invalid port') from exc
        if port not in (None, 443):
            raise urllib.error.URLError('refused redirect to non-443 port: %s' % port)
        new_host = (new_parts.hostname or '').rstrip('.').lower()
        if not new_host or new_host == 'localhost' or new_host.endswith('.localhost'):
            raise urllib.error.URLError('refused redirect to disallowed host: %s' % new_host)
        try:
            ip_obj = ipaddress.ip_address(new_host)
        except ValueError:
            ip_obj = None
        if ip_obj is not None and not ip_obj.is_global:
            raise urllib.error.URLError('refused redirect to non-global IP: %s' % new_host)

        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None

        old_host = (urllib.parse.urlsplit(req.full_url).hostname or '').rstrip('.').lower()
        old_domain = _matched_allowed_domain(old_host)
        new_domain = _matched_allowed_domain(new_host)
        if not old_domain or old_domain != new_domain:
            for hdr_map in (new_req.headers, new_req.unredirected_hdrs):
                for key in [k for k in hdr_map if k.lower() in _SENSITIVE_REDIRECT_HEADERS]:
                    del hdr_map[key]
        return new_req


def _get_https_opener():
    global _HTTPS_OPENER
    if _HTTPS_OPENER is None:
        director = urllib.request.OpenerDirector()
        for handler in (
            urllib.request.UnknownHandler(),
            urllib.request.HTTPDefaultErrorHandler(),
            urllib.request.HTTPSHandler(),
            SafeRedirectHandler(),
            urllib.request.HTTPErrorProcessor(),
        ):
            director.add_handler(handler)
        _HTTPS_OPENER = director
    return _HTTPS_OPENER


def _get_loopback_opener():
    global _LOOPBACK_OPENER
    if _LOOPBACK_OPENER is None:
        director = urllib.request.OpenerDirector()
        for handler in (
            urllib.request.UnknownHandler(),
            urllib.request.HTTPDefaultErrorHandler(),
            _LoopbackHTTPHandler(),
            urllib.request.HTTPErrorProcessor(),
        ):
            director.add_handler(handler)
        _LOOPBACK_OPENER = director
    return _LOOPBACK_OPENER


def _gunzip_bounded(data, max_bytes=None):
    """Decompress gzip bytes while capping total output to prevent decompression bombs."""
    if max_bytes is None:
        max_bytes = MAX_DECOMPRESSED_BYTES
    out = bytearray()
    remaining = data
    while remaining:
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        budget = max_bytes - len(out)
        chunk = decomp.decompress(remaining, budget + 1)
        if len(chunk) > budget or decomp.unconsumed_tail:
            raise ValueError('gzip payload exceeds %d bytes' % max_bytes)
        out.extend(chunk)
        tail = decomp.flush()
        if len(out) + len(tail) > max_bytes:
            raise ValueError('gzip payload exceeds %d bytes' % max_bytes)
        out.extend(tail)
        if not decomp.eof:
            raise ValueError('truncated gzip payload')
        remaining = decomp.unused_data
    return bytes(out)


class HTTPError(Exception):
    def __init__(self, status, body=b'', url='', blocked=False):
        Exception.__init__(self, 'HTTP %s' % status)
        self.status = status
        self.body = body
        self.url = url
        self.blocked = blocked  # Google's automated-queries page, or held back after one

    def json(self):
        try:
            return json.loads(self.body.decode('utf-8'))
        except ValueError:
            return {}


class _ServiceUnavailable(Exception):
    pass


def install_broker(instance):
    """Called by the service: this process's requests now go to its broker."""
    global _broker
    _broker = instance


def request(url, data=None, headers=None, method=None, timeout=20, priority=FOREGROUND):
    """Returns (status, body); raises HTTPError (status 0 when there was no response at all)."""
    headers = dict(headers or {})
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode('utf-8')
        headers.setdefault('Content-Type', 'application/x-www-form-urlencoded')
    if _broker is not None:
        try:
            return _broker.request(url, data, headers, method, timeout, priority)
        except broker.Blocked as exc:
            raise HTTPError(403, b'', url, blocked=True) from exc
    port = xbmcgui.Window(10000).getProperty(PORT_PROPERTY)
    if port:
        try:
            return _via_service(port, url, data, headers, method, timeout, priority)
        except _ServiceUnavailable as exc:
            kodi.log('request broker unavailable (%s), sending directly' % exc)
    _pace(url)
    return send(url, data, headers, method, timeout)


def request_json(url, data=None, headers=None, method=None, timeout=20, priority=FOREGROUND):
    _, body = request(url, data=data, headers=headers, method=method, timeout=timeout, priority=priority)
    return json.loads(body.decode('utf-8')) if body else {}


def send(url, data=None, headers=None, method=None, timeout=20):
    """Send one request now. Only the broker (and the fallback above) call this."""
    headers = dict(headers or {})
    headers.setdefault('Accept-Encoding', 'gzip')
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _open(req, timeout) as resp:
            body = resp.read()
            if (resp.headers.get('Content-Encoding') or '').lower() == 'gzip':
                try:
                    body = _gunzip_bounded(body)
                except (ValueError, zlib.error, OSError) as exc:
                    kodi.log('gzip decompression rejected for %s: %s' % (url.split('?')[0], exc))
                    raise HTTPError(502, b'', url) from exc
            return resp.status, body
    except urllib.error.HTTPError as exc:
        body = exc.read() or b''
        if exc.headers and (exc.headers.get('Content-Encoding') or '').lower() == 'gzip':
            try:
                body = _gunzip_bounded(body)
            except (ValueError, zlib.error, OSError):
                body = b''
        kodi.log('HTTP %s for %s' % (exc.code, url.split('?')[0]))
        raise HTTPError(exc.code, body, url, blocked=broker.is_block(exc.code, body)) from exc
    except (urllib.error.URLError, socket.timeout, ConnectionError) as exc:
        # No HTTP response at all (DNS, refused, timed out): status 0 so callers can tell.
        kodi.log('network error for %s: %s' % (url.split('?')[0], exc))
        raise HTTPError(0, b'', url) from exc


def _open(req, timeout):
    """Open the request through the proxy in the settings, when there is one."""
    scheme = urllib.parse.urlsplit(req.full_url).scheme.lower()
    if scheme not in ('https', 'http'):
        raise urllib.error.URLError('refused unsupported URL scheme: %s' % scheme)
    configured = proxy.configured()
    if configured is None:
        if scheme == 'https':
            return _get_https_opener().open(req, timeout=timeout)
        return _get_loopback_opener().open(req, timeout=timeout)
    return proxy.opener(configured).open(req, timeout=timeout)


def _via_service(port, url, data, headers, method, timeout, priority):
    """Send the request through the service's broker, so every process shares one queue and one
    pace per host. The request travels as a JSON envelope (the body base64-encoded, since JSON can't
    carry bytes); YouTube's status and whether it was blocked come back in X-Upstream-* headers, so the
    local server's own status only ever says whether the envelope itself got through."""
    envelope = {'url': url, 'method': method, 'headers': headers, 'timeout': timeout, 'priority': priority,
                'data': base64.b64encode(data).decode('ascii') if data else None}
    req = urllib.request.Request('http://127.0.0.1:%s/fetch' % port, json.dumps(envelope).encode('utf-8'),
                                 {'Content-Type': 'application/json'})
    try:
        with _get_loopback_opener().open(req, timeout=SERVICE_TIMEOUT) as resp:
            status = int(resp.headers.get('X-Upstream-Status') or 0)
            blocked = resp.headers.get('X-Upstream-Blocked') == '1'
            body = resp.read()
    except urllib.error.HTTPError as exc:  # the service refused the envelope itself
        raise _ServiceUnavailable('HTTP %s' % exc.code) from exc
    except (urllib.error.URLError, ConnectionError) as exc:
        raise _ServiceUnavailable(exc) from exc
    except socket.timeout as exc:
        raise HTTPError(0, b'', url) from exc
    if 200 <= status < 300:
        return status, body
    raise HTTPError(status, body, url, blocked=blocked)


def serve_envelope(raw, instance):
    """Service side of _via_service: run the envelope through the broker. Returns (headers, body)."""
    envelope = json.loads(raw.decode('utf-8'))
    url = envelope['url']
    if not allowed(url):
        return {'X-Upstream-Status': '0'}, b''
    data = base64.b64decode(envelope['data']) if envelope.get('data') else None
    try:
        status, body = instance.request(url, data, envelope.get('headers') or {}, envelope.get('method'),
                                        envelope.get('timeout') or 20, envelope.get('priority', FOREGROUND))
        blocked = False
    except HTTPError as exc:
        status, body, blocked = exc.status, exc.body, exc.blocked
    except broker.Blocked:
        status, body, blocked = 403, b'', True
    return {'X-Upstream-Status': str(status), 'X-Upstream-Blocked': '1' if blocked else '0'}, body or b''


def allowed(url):
    """The local server only forwards to Google's hosts over HTTPS:443, blocking SSRF and IP literals."""
    if not isinstance(url, str) or '\r' in url or '\n' in url:
        return False
    parts = urllib.parse.urlsplit(url)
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
    return any(host == d or host.endswith('.' + d)
               for d in ('youtube.com', 'googleapis.com', 'google.com', 'googlevideo.com', 'ytimg.com'))


def _pace(url):
    """Without the service, space requests to a paced host through a home-window property that every
    process of the add-on reads, plus a lock for the threads of this one."""
    gap = broker.GAPS.get(urllib.parse.urlsplit(url).hostname or '', 0)
    if gap <= 0:
        return
    window = xbmcgui.Window(10000)
    with _pace_lock:
        now = time.time()
        try:
            slot = max(now, float(window.getProperty(PACE_PROPERTY) or 0))
        except ValueError:
            slot = now
        window.setProperty(PACE_PROPERTY, repr(slot + gap))
    if slot > now:
        time.sleep(slot - now)
