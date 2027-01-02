# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The proxy from Settings > Advanced > Network, which everything the add-on fetches goes through.

HTTP proxies use urllib's own support (CONNECT for https). Stock Kodi's Python has no SOCKS support, so
SOCKS5 connections are opened here (RFC 1928, with RFC 1929 username/password sign-in) and urllib's
connections are given those sockets. The target's host name is sent to the SOCKS proxy rather than
looked up here, so a blocked or poisoned local DNS doesn't matter."""
import base64
import collections
import http.client
import socket
import struct
import urllib.parse
import urllib.request
from functools import partial

from . import kodi

NONE, HTTP, SOCKS5 = 0, 1, 2

Proxy = collections.namedtuple('Proxy', 'kind host port username password')

_SOCKS_ERRORS = {1: 'general failure', 2: 'connection not allowed by ruleset', 3: 'network unreachable',
                 4: 'host unreachable', 5: 'connection refused', 6: 'TTL expired',
                 7: 'command not supported', 8: 'address type not supported'}


class ProxyError(ConnectionError):
    """The SOCKS proxy refused the sign-in or the connection."""


def configured():
    """The proxy the settings name, or None when it's off or has no server."""
    kind = kodi.setting_int('proxy_type')
    host = kodi.setting('proxy_host').strip()
    if kind not in (HTTP, SOCKS5) or not host:
        return None
    return Proxy(kind, host, kodi.setting_int('proxy_port') or 1080,
                 kodi.setting('proxy_username'), kodi.setting('proxy_password'))


def opener(proxy):
    """A scheme-restricted urllib opener (zero FileHandler/FTPHandler, safe redirects) through `proxy`."""
    from . import http as yt_http

    director = urllib.request.OpenerDirector()
    if proxy.kind == HTTP:
        transport = (
            urllib.request.ProxyHandler({'http': _http_url(proxy), 'https': _http_url(proxy)}),
            urllib.request.HTTPHandler(),
            urllib.request.HTTPSHandler(),
        )
    else:
        # An empty ProxyHandler keeps urllib from also applying proxies named in the environment.
        transport = (
            urllib.request.ProxyHandler({}),
            _SocksHTTPHandler(proxy),
            _SocksHTTPSHandler(proxy),
        )
    for handler in (
        urllib.request.UnknownHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        yt_http.SafeRedirectHandler(),
        urllib.request.HTTPErrorProcessor(),
        *transport,
    ):
        director.add_handler(handler)
    return director


def https_connection(proxy, host, port=443, timeout=None):
    """An http.client connection to https://host:port through `proxy`, which can be kept open and reused
    for one request after another (the video relay does, so each byte range doesn't pay for a new
    proxy handshake and TLS)."""
    if proxy.kind == SOCKS5:
        return _SocksHTTPSConnection(host, port, timeout=timeout, proxy=proxy)
    connection = http.client.HTTPSConnection(proxy.host, proxy.port, timeout=timeout)
    headers = {}
    if proxy.username:
        credentials = ('%s:%s' % (proxy.username, proxy.password)).encode('utf-8')
        headers['Proxy-Authorization'] = 'Basic ' + base64.b64encode(credentials).decode('ascii')
    connection.set_tunnel(host, port, headers=headers)
    return connection


def _http_url(proxy):
    """http://user:password@host:port; urllib signs in to the proxy with the credentials in it."""
    auth = ''
    if proxy.username:
        auth = '%s:%s@' % (urllib.parse.quote(proxy.username, safe=''), urllib.parse.quote(proxy.password, safe=''))
    host = '[%s]' % proxy.host if ':' in proxy.host else proxy.host  # an IPv6 address
    return 'http://%s%s:%d' % (auth, host, proxy.port)


def socks5_connect(proxy, host, port, timeout=None):
    """A socket to host:port through the SOCKS5 proxy, ready to talk to the target."""
    sock = socket.create_connection((proxy.host, proxy.port), timeout)
    try:
        _socks5_sign_in(sock, proxy)
        _socks5_request(sock, host, port)
    except BaseException:
        sock.close()
        raise
    return sock


def _socks5_sign_in(sock, proxy):
    """Offer no sign-in, plus username/password when there is one, and do the one the proxy picks."""
    methods = b'\x00\x02' if proxy.username else b'\x00'
    sock.sendall(b'\x05' + bytes([len(methods)]) + methods)
    version, method = _recv_exact(sock, 2)
    if version != 5:
        raise ProxyError('not a SOCKS5 proxy')
    if method == 0x02 and proxy.username:
        user = proxy.username.encode('utf-8')
        password = (proxy.password or '').encode('utf-8')
        if not (1 <= len(user) <= 255) or not (1 <= len(password) <= 255):
            raise ProxyError('SOCKS5 username and password must each be 1..255 bytes')
        sock.sendall(b'\x01' + bytes([len(user)]) + user + bytes([len(password)]) + password)
        if _recv_exact(sock, 2)[1] != 0:
            raise ProxyError('the SOCKS5 proxy refused the username or password')
    elif method != 0x00:
        raise ProxyError('the SOCKS5 proxy wants a sign-in method this add-on does not offer')


def _socks5_request(sock, host, port):
    """CONNECT to host:port by name (address type 3), then skip past the proxy's bound address."""
    try:
        name = host.encode('idna')
    except UnicodeError as exc:
        raise ProxyError('SOCKS5 target host is not a valid domain name') from exc
    if not (1 <= len(name) <= 255):
        raise ProxyError('SOCKS5 target host must be 1..255 bytes')
    if not isinstance(port, int) or not (1 <= port <= 65535):
        raise ProxyError('SOCKS5 target port must be 1..65535')
    sock.sendall(b'\x05\x01\x00\x03' + bytes([len(name)]) + name + struct.pack('>H', port))
    _, reply, _, address_type = _recv_exact(sock, 4)
    if reply != 0:
        raise ProxyError('SOCKS5 proxy: %s' % _SOCKS_ERRORS.get(reply, 'error %d' % reply))
    if address_type == 1:
        _recv_exact(sock, 4 + 2)
    elif address_type == 4:
        _recv_exact(sock, 16 + 2)
    elif address_type == 3:
        _recv_exact(sock, _recv_exact(sock, 1)[0] + 2)
    else:
        raise ProxyError('SOCKS5 proxy sent an unknown address type %d' % address_type)


def _recv_exact(sock, count):
    data = b''
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ProxyError('the SOCKS5 proxy closed the connection')
        data += chunk
    return data


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, proxy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._proxy = proxy

    def connect(self):
        self.sock = socks5_connect(self._proxy, self.host, self.port, self.timeout)


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, proxy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._proxy = proxy

    def connect(self):
        sock = socks5_connect(self._proxy, self.host, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _SocksHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, proxy):
        super().__init__()
        self._proxy = proxy

    def http_open(self, req):
        return self.do_open(partial(_SocksHTTPConnection, proxy=self._proxy), req)


class _SocksHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, proxy):
        super().__init__()
        self._proxy = proxy

    def https_open(self, req):
        return self.do_open(partial(_SocksHTTPSConnection, proxy=self._proxy), req, context=self._context)
