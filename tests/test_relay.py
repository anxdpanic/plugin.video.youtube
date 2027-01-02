import http.client
import http.server
import threading
import urllib.error
import urllib.request

import pytest
import xbmcaddon
from test_proxy import _serve, _socks_server, _use

from resources.lib.youtube import proxy, relay, service

VIDEO = bytes(range(256)) * 64  # 16 KB of "video"


class _VideoHost(http.server.BaseHTTPRequestHandler):
    """A googlevideo stand-in: byte ranges of VIDEO, a redirect, and a live playlist. Keeps connections
    open (HTTP/1.1) and counts them, so reuse can be seen."""
    protocol_version = 'HTTP/1.1'
    connections = set()

    def do_GET(self):  # noqa: N802
        _VideoHost.connections.add(self.client_address)
        path = self.path.split('?')[0]
        if path == '/moved':
            self._answer(302, b'', {'Location': '/videoplayback?moved=1'})
        elif path == '/live/index.m3u8':
            body = b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:5.0,\nseg1.ts\nhttps://elsewhere.example/seg2.ts\n'
            self._answer(200, body, {'Content-Type': 'application/vnd.apple.mpegurl'})
        elif path == '/videoplayback':
            start, _, end = self.headers.get('Range', 'bytes=0-').split('=')[1].partition('-')
            start, end = int(start), int(end or len(VIDEO) - 1)
            self._answer(206, VIDEO[start:end + 1], {'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes',
                                                     'Content-Range': 'bytes %d-%d/%d' % (start, end, len(VIDEO))})
        else:
            self._answer(404, b'')

    def _answer(self, status, body, headers=None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def relay_setup(monkeypatch):
    """The service's HTTP server with the relay, a SOCKS5 proxy, and a video host on localhost. The host
    speaks plain HTTP, so the relay's https connections are swapped for plain ones to it."""
    host = _serve(http.server.ThreadingHTTPServer(('127.0.0.1', 0), _VideoHost))
    socks = _socks_server()
    _use(monkeypatch, proxy.SOCKS5, socks.server_address[1])
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'proxy_video', True)
    host_port = host.server_address[1]
    monkeypatch.setattr(proxy, 'https_connection', lambda configured, name, port=443, timeout=None:
                        proxy._SocksHTTPConnection(name, host_port, timeout=timeout, proxy=configured))
    monkeypatch.setattr(relay.yt_http, 'allowed', lambda address: address.startswith('https://localhost/'))
    monkeypatch.setattr(relay, '_pool', relay._Pool())
    _VideoHost.connections = set()
    server = service._Server(('127.0.0.1', 0), service._Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], socks
    server.shutdown()
    socks.shutdown()
    host.shutdown()


def _get(address, headers=None):
    with urllib.request.urlopen(urllib.request.Request(address, headers=headers or {}), timeout=10) as resp:
        return resp.status, dict(resp.headers), resp.read()


def test_relay_address_round_trip():
    address = relay.url('https://rr1---sn-x.googlevideo.com/videoplayback?id=1&itag=137', 61152, 'abcdefghijk')
    assert address.startswith('http://127.0.0.1:61152/relay/') and address.endswith('?v=abcdefghijk')
    path = address.split('61152', 1)[1]
    assert relay.upstream_of(path) == 'https://rr1---sn-x.googlevideo.com/videoplayback?id=1&itag=137'


@pytest.mark.parametrize('path', ['/relay/aHR0cHM6Ly9ldmlsLmV4YW1wbGUv',  # https://evil.example/
                                  '/relay/!!!', '/mpd/abcdefghijk.mpd'])
def test_relay_refuses_anything_but_google(path):
    assert relay.upstream_of(path) is None


def test_mpd_stream_addresses_go_to_the_relay_but_local_ones_stay():
    manifest = ('<BaseURL>https://rr1.googlevideo.com/videoplayback?a=1&amp;b=2</BaseURL>\n'
                '<BaseURL>http://127.0.0.1:61152/sub/abcdefghijk/0.vtt</BaseURL>')
    first, second = relay.rewrite_mpd(manifest, 61152).splitlines()
    token = first[len('<BaseURL>http://127.0.0.1:61152/relay/'):-len('</BaseURL>')]
    assert relay.upstream_of('/relay/' + token) == 'https://rr1.googlevideo.com/videoplayback?a=1&b=2'
    assert second == '<BaseURL>http://127.0.0.1:61152/sub/abcdefghijk/0.vtt</BaseURL>'


def test_playlist_addresses_go_to_the_relay():
    playlist = ('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,URI="audio/index.m3u8"\n'
                '#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://manifest.googlevideo.com/v/720.m3u8\n')
    lines = relay.rewrite_playlist(playlist, 'https://manifest.googlevideo.com/api/master.m3u8', 1).splitlines()
    media_token = lines[1].split('/relay/')[1].rstrip('"')
    assert relay.upstream_of('/relay/' + media_token) == 'https://manifest.googlevideo.com/api/audio/index.m3u8'
    assert relay.upstream_of('/relay/' + lines[3].split('/relay/')[1]) == 'https://manifest.googlevideo.com/v/720.m3u8'


def test_relay_passes_byte_ranges_through_the_proxy(relay_setup):
    port, socks = relay_setup
    status, headers, body = _get(relay.url('https://localhost/videoplayback?id=1', port), {'Range': 'bytes=100-199'})
    assert (status, body) == (206, VIDEO[100:200])
    assert headers['Content-Range'] == 'bytes 100-199/%d' % len(VIDEO)
    assert socks.names == ['localhost']


def test_relay_follows_redirects(relay_setup):
    port, _ = relay_setup
    status, _, body = _get(relay.url('https://localhost/moved', port), {'Range': 'bytes=0-9'})
    assert (status, body) == (206, VIDEO[:10])


def test_relay_reuses_its_connection_to_the_video_host(relay_setup):
    port, _ = relay_setup
    for start in range(0, 1000, 100):
        _get(relay.url('https://localhost/videoplayback', port), {'Range': 'bytes=%d-%d' % (start, start + 99)})
    assert len(_VideoHost.connections) == 1


def test_relay_rewrites_playlists_it_passes_on(relay_setup):
    port, _ = relay_setup
    _, _, body = _get(relay.url('https://localhost/live/index.m3u8', port))
    lines = body.decode().splitlines()
    assert relay.upstream_of('/relay/' + lines[1].split('/relay/')[1].rstrip('"')) == 'https://localhost/live/init.mp4'
    assert relay.upstream_of('/relay/' + lines[3].split('/relay/')[1]) == 'https://localhost/live/seg1.ts'
    assert lines[4] == 'https://elsewhere.example/seg2.ts'  # not a host the relay may fetch


def test_relay_is_off_without_a_proxy(relay_setup, monkeypatch):
    port, _ = relay_setup
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'proxy_type', proxy.NONE)
    assert not relay.enabled()
    with pytest.raises(urllib.error.HTTPError) as caught:
        _get(relay.url('https://localhost/videoplayback', port))
    assert caught.value.code == 404


@pytest.mark.parametrize('address', ['https://i.ytimg.com/vi/abcdefghijk/maxresdefault.jpg',
                                     'https://yt3.ggpht.com/abc=s176-c-k',
                                     'https://yt3.googleusercontent.com/abc=w2560-fcrop64=1'])
def test_youtube_images_go_to_the_relay(address):
    relayed = relay.image(address, 61152)
    assert relayed.startswith('http://127.0.0.1:61152/relay/')
    assert relay.upstream_of(relayed.split('61152', 1)[1]) == address


@pytest.mark.parametrize('address', ['DefaultFolder.png', '/addon/resources/media/home.png',
                                     'https://lh3.googleusercontent.com/someone-elses-file',
                                     'http://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'])
def test_other_images_are_left_alone(address):
    assert relay.image(address, 61152) == address


def test_protocol_relative_images_are_made_https():
    relayed = relay.image('//i.ytimg.com/vi/abcdefghijk/hqdefault.jpg', 1)
    assert relay.upstream_of(relayed.split(':1', 1)[1]) == 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'


def test_set_art_relays_images_only_with_a_proxy(monkeypatch):
    import xbmcgui
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '61152')
    art = {'thumb': 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg', 'icon': 'DefaultVideo.png', 'fanart': ''}
    _use(monkeypatch, proxy.NONE, 1)
    li = xbmcgui.ListItem()
    relay.set_art(li, art)
    assert li.art == art
    _use(monkeypatch, proxy.SOCKS5, 1080)
    li = xbmcgui.ListItem()
    relay.set_art(li, art)
    assert li.art['thumb'].startswith('http://127.0.0.1:61152/relay/')
    assert (li.art['icon'], li.art['fanart']) == ('DefaultVideo.png', '')


@pytest.mark.parametrize('address', [
    'https://user:pass@i.ytimg.com/vi/abcdefghijk/hqdefault.jpg',
    'https://i.ytimg.com:8443/vi/abcdefghijk/hqdefault.jpg',
    'https://i.ytimg.com:99999/vi/abcdefghijk/hqdefault.jpg',
    'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg\r\nX-Evil: 1',
    'https://127.0.0.1/avatar.jpg',
])
def test_is_image_rejects_userinfo_non_443_crlf_and_ips(address):
    assert not relay._is_image(address)


def test_relay_allows_image_redirects_between_youtube_image_hosts(monkeypatch):
    class _FakeResp:
        def __init__(self, status, location=None):
            self.status = status
            self._location = location

        def getheader(self, name):
            return self._location if name.lower() == 'location' else None

        def read(self, amt=None):
            return b'IMG' if amt is None else b'IMG'[:amt]

    class _FakeConn:
        def __init__(self, script):
            self._script = script

        def request(self, method, target, headers=None):
            pass

        def getresponse(self):
            return self._script.pop(0)

        def close(self):
            pass

    cfg = proxy.Proxy(proxy.SOCKS5, '127.0.0.1', 1080, '', '')

    def run_send(start_url, target_url):
        script = [_FakeResp(302, target_url), _FakeResp(200)]
        monkeypatch.setattr(relay, '_pool', relay._Pool())
        monkeypatch.setattr(proxy, 'https_connection', lambda *a, **kw: _FakeConn(script))
        return relay._send(cfg, 'GET', start_url, {})

    _, _, resp, final = run_send('https://yt3.ggpht.com/avatar1', 'https://yt3.googleusercontent.com/avatar2')
    assert resp.status == 200 and final == 'https://yt3.googleusercontent.com/avatar2'

    with pytest.raises(http.client.HTTPException):
        run_send('https://yt3.ggpht.com/avatar1', 'https://evil.example/x')
    with pytest.raises(http.client.HTTPException):
        run_send('https://rr1.googlevideo.com/videoplayback', 'https://yt3.googleusercontent.com/x')


def test_relay_bounds_redirect_drain_playlist_read_and_closes_pool(monkeypatch):
    import io

    closed = []

    class _FakeResp:
        def __init__(self, status, location, body):
            self.status = status
            self._location = location
            self._body = body

        def getheader(self, name):
            if name.lower() == 'location':
                return self._location
            if name.lower() == 'content-type':
                return 'application/vnd.apple.mpegurl'
            return None

        def read(self, amt=None):
            return self._body if amt is None else self._body[:amt]

    class _FakeConn:
        def __init__(self, resp, cid):
            self._resp = resp
            self._cid = cid

        def request(self, method, target, headers=None):
            pass

        def getresponse(self):
            return self._resp

        def close(self):
            closed.append(self._cid)

    conns = [
        _FakeConn(_FakeResp(302, 'https://rr2.googlevideo.com/v', b'X' * (relay.MAX_REDIRECT_DRAIN_BYTES + 16)), 1),
        _FakeConn(_FakeResp(200, None, b'#EXTM3U\n'), 2),
    ]
    pool = relay._Pool()
    monkeypatch.setattr(relay, '_pool', pool)
    monkeypatch.setattr(proxy, 'https_connection', lambda *a, **kw: conns.pop(0))
    cfg = proxy.Proxy(proxy.SOCKS5, '127.0.0.1', 1080, '', '')
    key, conn2, _, _ = relay._send(cfg, 'GET', 'https://rr1.googlevideo.com/v', {})
    assert 1 in closed
    pool.give_back(key, conn2)
    relay.close_pool()
    assert 2 in closed

    class _FakeHandler:
        def __init__(self):
            self.errors = []
            self.wfile = io.BytesIO()

        def send_error(self, code):
            self.errors.append(code)

        def send_response(self, code):
            pass

        def send_header(self, key, value):
            pass

        def end_headers(self):
            pass

    monkeypatch.setattr(relay, 'MAX_PLAYLIST_BYTES', 1024)
    handler = _FakeHandler()
    ok = relay._send_playlist(
        handler,
        _FakeResp(200, None, b'A' * 2048),
        'https://manifest.googlevideo.com/live.m3u8',
        61152,
    )
    assert ok is False and handler.errors == [502]
