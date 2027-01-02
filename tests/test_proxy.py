import base64
import http.server
import socket
import socketserver
import struct
import threading
import urllib.error
import urllib.request

import pytest
import xbmcaddon

from resources.lib.youtube import http as yt_http
from resources.lib.youtube import proxy


class _Target(http.server.BaseHTTPRequestHandler):
    """The site the requests are for: answers with the Host header it was sent."""

    def do_GET(self):  # noqa: N802
        body = ('target saw %s' % self.headers.get('Host')).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _HttpProxy(http.server.BaseHTTPRequestHandler):
    """An HTTP proxy stand-in: answers itself with the request line and sign-in it was sent."""

    def do_GET(self):  # noqa: N802
        body = ('proxy saw %s auth=%s' % (self.path, self.headers.get('Proxy-Authorization'))).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Socks5(socketserver.BaseRequestHandler):
    """A SOCKS5 proxy stand-in: username/password sign-in when the server has credentials, CONNECT by
    host name only (so the name is looked up here, not by the client), then relays bytes both ways."""

    def handle(self):
        sock = self.request
        _, count = sock.recv(2)
        methods = sock.recv(count)
        if self.server.credentials:
            if 2 not in methods:
                sock.sendall(b'\x05\xff')
                return
            sock.sendall(b'\x05\x02')
            sock.recv(1)
            user = sock.recv(sock.recv(1)[0])
            password = sock.recv(sock.recv(1)[0])
            ok = (user, password) == self.server.credentials
            sock.sendall(b'\x01' + (b'\x00' if ok else b'\x01'))
            if not ok:
                return
        else:
            sock.sendall(b'\x05\x00')
        _, command, _, address_type = sock.recv(4)
        assert (command, address_type) == (1, 3)  # CONNECT, by name
        name = sock.recv(sock.recv(1)[0]).decode()
        port = struct.unpack('>H', sock.recv(2))[0]
        self.server.names.append(name)
        upstream = socket.create_connection((name, port))
        sock.sendall(b'\x05\x00\x00\x01' + socket.inet_aton('127.0.0.1') + struct.pack('>H', port))
        threading.Thread(target=_pipe, args=(upstream, sock), daemon=True).start()
        _pipe(sock, upstream)


def _pipe(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def target():
    server = _serve(http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Target))
    yield server.server_address[1]
    server.shutdown()


def _socks_server(credentials=None):
    server = socketserver.ThreadingTCPServer(('127.0.0.1', 0), _Socks5)
    server.daemon_threads = True
    server.credentials = credentials
    server.names = []
    return _serve(server)


def _use(monkeypatch, kind, port, username='', password=''):
    for key, value in (('proxy_type', kind), ('proxy_host', '127.0.0.1'), ('proxy_port', port),
                       ('proxy_username', username), ('proxy_password', password)):
        monkeypatch.setitem(xbmcaddon.SETTINGS, key, value)


@pytest.mark.parametrize('kind, host, expected', [
    (proxy.NONE, '127.0.0.1', None),
    (proxy.SOCKS5, '  ', None),
    (proxy.SOCKS5, ' 10.0.0.2 ', proxy.Proxy(proxy.SOCKS5, '10.0.0.2', 1080, '', '')),
    (proxy.HTTP, 'proxy.example', proxy.Proxy(proxy.HTTP, 'proxy.example', 1080, '', '')),
])
def test_configured_needs_a_type_and_a_server(monkeypatch, kind, host, expected):
    _use(monkeypatch, kind, 1080)
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'proxy_host', host)
    assert proxy.configured() == expected


def test_no_proxy_sends_directly(monkeypatch, target):
    _use(monkeypatch, proxy.NONE, 1)
    assert yt_http.send('http://127.0.0.1:%d/' % target) == (200, b'target saw 127.0.0.1:%d' % target)


def test_socks5_carries_the_request_and_leaves_the_name_to_the_proxy(monkeypatch, target):
    socks = _socks_server()
    _use(monkeypatch, proxy.SOCKS5, socks.server_address[1])
    status, body = yt_http.send('http://localhost:%d/' % target)
    assert (status, body) == (200, b'target saw localhost:%d' % target)
    assert socks.names == ['localhost']
    socks.shutdown()


def test_socks5_signs_in(monkeypatch, target):
    socks = _socks_server(credentials=(b'user', b'p@ss'))
    _use(monkeypatch, proxy.SOCKS5, socks.server_address[1], 'user', 'p@ss')
    assert yt_http.send('http://localhost:%d/' % target)[0] == 200
    socks.shutdown()


def test_socks5_refused_sign_in_reads_as_no_response(monkeypatch, target):
    socks = _socks_server(credentials=(b'user', b'right'))
    _use(monkeypatch, proxy.SOCKS5, socks.server_address[1], 'user', 'wrong')
    with pytest.raises(yt_http.HTTPError) as caught:
        yt_http.send('http://localhost:%d/' % target)
    assert caught.value.status == 0
    socks.shutdown()


def test_http_proxy_gets_the_full_url_and_the_sign_in(monkeypatch):
    server = _serve(http.server.ThreadingHTTPServer(('127.0.0.1', 0), _HttpProxy))
    _use(monkeypatch, proxy.HTTP, server.server_address[1], 'user', 'p:ss')
    status, body = yt_http.send('http://www.youtube.com/feed')
    expected = 'Basic ' + base64.b64encode(b'user:p:ss').decode()
    assert (status, body.decode()) == (200, 'proxy saw http://www.youtube.com/feed auth=%s' % expected)
    server.shutdown()


def test_http_proxy_url_quotes_credentials_and_brackets_ipv6():
    assert proxy._http_url(proxy.Proxy(proxy.HTTP, '::1', 8080, 'a b', 'c@d')) == 'http://a%20b:c%40d@[::1]:8080'


def test_proxy_opener_omits_file_and_ftp_handlers_and_uses_safe_redirects():
    for cfg in (proxy.Proxy(proxy.HTTP, '127.0.0.1', 8080, '', ''),
                proxy.Proxy(proxy.SOCKS5, '127.0.0.1', 1080, '', '')):
        op = proxy.opener(cfg)
        types = tuple(type(h) for h in op.handlers)
        assert yt_http.SafeRedirectHandler in types
        assert urllib.request.FileHandler not in types
        assert urllib.request.FTPHandler not in types
        for disallowed in ('file:///etc/passwd', 'ftp://example.com/x'):
            with pytest.raises(urllib.error.URLError):
                op.open(disallowed, timeout=1)


def test_socks5_rejects_out_of_bounds_credentials_and_target():
    class _FakeSock:
        def __init__(self, replies):
            self._replies = list(replies)

        def sendall(self, data):
            pass

        def recv(self, count):
            return self._replies.pop(0) if self._replies else b''

    for user, password in (('u' * 256, 'p'), ('u', 'p' * 256), ('u', '')):
        cfg = proxy.Proxy(proxy.SOCKS5, '127.0.0.1', 1080, user, password)
        with pytest.raises(proxy.ProxyError):
            proxy._socks5_sign_in(_FakeSock([b'\x05\x02']), cfg)

    for host, port in (('', 443), ('a' * 60 + '.' + 'b' * 60 + '.' + 'c' * 60 + '.' + 'd' * 60 + '.' + 'e' * 20, 443),
                       ('www.youtube.com', 0), ('www.youtube.com', 70000)):
        with pytest.raises(proxy.ProxyError):
            proxy._socks5_request(_FakeSock([]), host, port)
