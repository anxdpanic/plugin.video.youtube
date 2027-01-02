import socket

import pytest
import xbmc
import xbmcaddon
import xbmcgui

from resources.lib.youtube import service


def busy_port():
    """A listening socket holding a port, like another Kodi service or program would."""
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen(1)
    return sock


def published():
    value = xbmcgui.Window(10000).getProperty(service.PORT_PROPERTY)
    return int(value) if value else None


def free_port():
    sock = busy_port()
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
def httpd():
    instance = service.Httpd(xbmcgui.Window(10000))
    yield instance
    instance.stop()


def test_default_port_is_not_the_earlier_default_and_avoids_ephemeral_range():
    assert service.DEFAULT_PORT != 50152  # earlier plugin.video.youtube versions' default
    fallbacks = [p for p in service.candidate_ports(service.DEFAULT_PORT) if p]
    assert all(p > 60999 for p in fallbacks)  # above Linux's default ephemeral range


@pytest.mark.parametrize('setting, expected', [
    (61200, 61200),
    (0, 0),                                  # any free port
    (80, service.DEFAULT_PORT),              # needs root
    (70000, service.DEFAULT_PORT),
])
def test_wanted_port_reads_and_checks_the_setting(setting, expected):
    xbmcaddon.SETTINGS['service_port'] = setting
    assert service.wanted_port() == expected


def test_candidate_ports():
    assert service.candidate_ports(61152) == (61152, 61153, 61154, 0)
    assert service.candidate_ports(65535) == (65535, 0)
    assert service.candidate_ports(0) == (0,)


def test_starts_on_the_chosen_port(httpd):
    port = free_port()
    assert httpd.start(port)
    assert httpd.port == port == published()
    assert xbmcgui.NOTIFICATIONS == []


def test_busy_port_falls_back_and_says_so(httpd):
    xbmcaddon.STRINGS[30146] = 'Port %d is in use, using %d'  # loaded
    holder = busy_port()
    taken = holder.getsockname()[1]
    try:
        assert httpd.start(taken)
    finally:
        holder.close()
    assert httpd.port != taken and published() == httpd.port
    assert any('port %d unavailable' % taken in msg for _, msg in xbmc.LOG)
    [(_, message, icon)] = xbmcgui.NOTIFICATIONS
    assert icon == xbmcgui.NOTIFICATION_WARNING
    assert message == 'Port %d is in use, using %d' % (taken, httpd.port)


def test_any_free_port_needs_no_notice(httpd):
    assert httpd.start(0)
    assert httpd.port and xbmcgui.NOTIFICATIONS == []


def test_changing_the_setting_moves_the_server(httpd):
    first, second = free_port(), free_port()
    httpd.start(first)
    xbmcaddon.SETTINGS['service_port'] = second
    httpd.follow_setting()
    assert httpd.port == second == published()
    # The old port is released straight away.
    again = socket.socket()
    again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    again.bind(('127.0.0.1', first))
    again.close()


def test_unchanged_setting_keeps_the_server(httpd):
    port = free_port()
    xbmcaddon.SETTINGS['service_port'] = port
    httpd.start(port)
    server = httpd.server
    httpd.follow_setting()
    assert httpd.server is server


def test_failed_move_keeps_the_old_server(httpd, monkeypatch):
    httpd.start(free_port())
    server = httpd.server
    monkeypatch.setattr(service, '_start_server', lambda ports: None)
    xbmcaddon.SETTINGS['service_port'] = free_port()
    httpd.follow_setting()
    assert httpd.server is server and published() == httpd.port


def run_service(monkeypatch, during=None):
    """Run the service until Kodi asks it to stop, calling during(port) while it is up."""
    xbmcaddon.SETTINGS['service_port'] = 0
    seen = {}

    def wait(self, timeout=0):
        seen['port'] = published()
        if during:
            during(seen['port'])
        return True

    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', wait)
    service.run()
    return seen['port']


def test_service_releases_port_and_property_on_exit(monkeypatch):
    port = run_service(monkeypatch)
    assert published() is None
    again = socket.socket()
    again.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    again.bind(('127.0.0.1', port))
    again.close()


def test_exiting_service_keeps_a_newer_instances_port(monkeypatch):
    # An add-on update starts the new service before the old one has stopped; the new one
    # publishes its own port, and the old one must not clear it on the way out.
    def newer_instance_started(port):
        xbmcgui.Window(10000).setProperty(service.PORT_PROPERTY, str(port + 1))

    port = run_service(monkeypatch, newer_instance_started)
    assert published() == port + 1


def test_service_follows_a_port_change_while_running(monkeypatch):
    target = free_port()
    ticks = []

    def wait(self, timeout=0):
        ticks.append(published())
        if len(ticks) == 1:
            xbmcaddon.SETTINGS['service_port'] = target
            self.onSettingsChanged()
            return False
        return True

    xbmcaddon.SETTINGS['service_port'] = 0
    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', wait)
    service.run()
    assert ticks[1] == target


def test_failed_port_switch_does_not_stop_the_service(monkeypatch):
    ticks = []

    def wait(self, timeout=0):
        ticks.append(published())
        if len(ticks) == 1:
            self.onSettingsChanged()
        return len(ticks) > 2

    def broken(self):
        raise TypeError('boom')

    xbmcaddon.SETTINGS['service_port'] = 0
    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', wait)
    monkeypatch.setattr(service.Httpd, 'follow_setting', broken)
    service.run()
    assert len(ticks) == 3 and ticks[2] == ticks[0]
    assert any('boom' in msg for _, msg in xbmc.LOG)


@pytest.mark.parametrize('name, path, content_type', [
    ('abcdefghijk.mpd', '/mpd/abcdefghijk.mpd', 'application/dash+xml'),
    ('abcdefghijk.m3u8', '/hls/abcdefghijk.m3u8', 'application/vnd.apple.mpegurl'),
])
def test_serves_the_files_written_for_the_player(httpd, name, path, content_type):
    import urllib.error
    import urllib.request

    from resources.lib.youtube import kodi
    with open(kodi.temp_file(name), 'w', encoding='utf-8') as handle:
        handle.write('body')
    assert httpd.start(free_port())
    with urllib.request.urlopen('http://127.0.0.1:%d%s' % (httpd.port, path), timeout=5) as resp:
        assert resp.read() == b'body' and resp.headers['Content-Type'] == content_type
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen('http://127.0.0.1:%d/hls/zzzzzzzzzzz.m3u8' % httpd.port, timeout=5)


def test_an_avatar_is_looked_up_when_kodi_asks_for_it(httpd, monkeypatch):
    import http.client

    from resources.lib.youtube import art
    channel_id = 'UC' + 'a' * 22
    asked = []

    def about(api_channel_id):
        asked.append(api_channel_id)
        return {'banner': 'https://yt3.ggpht.com/banner', 'avatar': 'https://yt3.ggpht.com/avatar'}

    monkeypatch.setattr(art, 'about_art_fetcher', lambda priority=None: about)
    assert httpd.start(free_port())
    for _ in range(2):
        connection = http.client.HTTPConnection('127.0.0.1', httpd.port, timeout=5)
        connection.request('GET', art.AVATAR_PATH + channel_id)
        resp = connection.getresponse()
        assert resp.status == 302 and resp.headers['Location'] == 'https://yt3.ggpht.com/avatar'
        connection.close()
    assert asked == [channel_id]  # remembered after the first time
    assert art.Banners().get(channel_id) == 'https://yt3.ggpht.com/banner'


def test_a_refused_sabr_reload_logs_youtubes_reason(httpd, monkeypatch):
    import urllib.error
    import urllib.request

    from resources.lib.youtube import kodi, sabr
    refused = {'playabilityStatus': {'status': 'LOGIN_REQUIRED', 'reason': 'Sign in to confirm you\u2019re not a bot'}}
    monkeypatch.setattr(service.InnerTube, 'player_reload', lambda self, video_id, key, token=None: refused)
    logged = []
    monkeypatch.setattr(kodi, 'log', logged.append)
    assert httpd.start(free_port())
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen('http://127.0.0.1:%d%sabcdefghijk/ios?reason=requested' % (httpd.port, sabr.PATH),
                               timeout=5)
    assert error.value.code == 502
    assert ('SABR reload for abcdefghijk has no SABR address: LOGIN_REQUIRED '
            '(Sign in to confirm you\u2019re not a bot)') in logged


def sabr_reload(httpd, query):
    """(status, body) of a SABR reload request to the running server."""
    import urllib.error
    import urllib.request

    from resources.lib.youtube import sabr
    url = 'http://127.0.0.1:%d%sabcdefghijk/android?%s' % (httpd.port, sabr.PATH, query)
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.read().decode('utf-8')
    except urllib.error.HTTPError as error:
        return error.code, ''


def refused_with_token(monkeypatch):
    """player_reload refusing any request with a token and giving a SABR address without one; its calls' tokens."""
    playable = {'streamingData': {'serverAbrStreamingUrl': 'https://rr1.googlevideo.com/videoplayback?sabr=1'},
                'playerConfig': {'mediaCommonConfig': {'mediaUstreamerRequestConfig': {
                    'videoPlaybackUstreamerConfig': 'config'}}}}
    refused = {'playabilityStatus': {'status': 'UNPLAYABLE', 'reason': 'This content isn\u2019t available.'}}
    tokens = []

    def player_reload(self, video_id, key, token=None):
        tokens.append(token)
        return refused if token else playable

    monkeypatch.setattr(service.InnerTube, 'player_reload', player_reload)
    return tokens


def test_a_reload_refused_with_the_servers_token_is_asked_again_without_it(httpd, monkeypatch):
    import urllib.parse

    tokens = refused_with_token(monkeypatch)
    assert httpd.start(free_port())
    status, body = sabr_reload(httpd, 'reason=requested&token=Cj8a%253D')
    assert status == 200
    assert urllib.parse.parse_qs(body) == {'url': ['https://rr1.googlevideo.com/videoplayback?sabr=1'],
                                           'ustreamer_config': ['config']}
    assert tokens == ['Cj8a%3D', None]


def test_a_reload_without_a_token_is_asked_once(httpd, monkeypatch):
    tokens = refused_with_token(monkeypatch)
    assert httpd.start(free_port())
    assert sabr_reload(httpd, 'reason=expired')[0] == 200
    assert tokens == [None]


@pytest.fixture
def one_subtitle(monkeypatch):
    import json
    import os

    from resources.lib.youtube import http, kodi
    url = 'https://www.youtube.com/api/timedtext?v=abcdefghijk'
    os.makedirs(kodi.TEMP_DIR, exist_ok=True)
    with open(os.path.join(kodi.TEMP_DIR, 'abcdefghijk.subs.json'), 'w', encoding='utf-8') as handle:
        json.dump({'ua': 'ua', 'urls': [url, url + '&kind=asr&lang=en&fmt=vtt']}, handle)
    answer = {}
    monkeypatch.setattr(http, 'request', lambda url, **kwargs: (200, answer['body']))
    return answer


def test_ttml_subtitles_are_passed_on(one_subtitle):
    one_subtitle['body'] = b'<?xml version="1.0" encoding="utf-8" ?><tt xml:lang="en"></tt>'
    assert service._subtitle('abcdefghijk', 0, 'ttml') == one_subtitle['body']


def test_a_broken_track_becomes_an_empty_one_in_its_format(one_subtitle):
    one_subtitle['body'] = b'<html>error</html>'
    assert service._subtitle('abcdefghijk', 0, 'ttml') == service.SUBTITLE_REPLIES['ttml'][2]
    assert service._subtitle('abcdefghijk', 0, 'vtt') == b'WEBVTT\n\n'
    assert service.SUBTITLE.match('/sub/abcdefghijk/0.ttml').group(3) == 'ttml'


POSITIONED = (b'WEBVTT\nKind: captions\nLanguage: en\n\n'
              b'00:00:01.000 --> 00:00:03.000 align:start position:0%\n'
              b'one<00:00:02.000><c> two</c>\n\n'
              b'00:00:03.000 --> 00:00:05.000 align:start position:0%\n'
              b'three\n')


def test_auto_generated_captions_are_not_held_at_the_left(one_subtitle):
    one_subtitle['body'] = POSITIONED
    assert service._subtitle('abcdefghijk', 1, 'vtt') == POSITIONED.replace(b' align:start position:0%', b'')


def test_uploaded_captions_keep_their_position(one_subtitle):
    one_subtitle['body'] = POSITIONED
    assert service._subtitle('abcdefghijk', 0, 'vtt') == POSITIONED


def test_subtitle_rejects_disallowed_urls(monkeypatch):
    import json
    import os

    from resources.lib.youtube import http, kodi
    os.makedirs(kodi.TEMP_DIR, exist_ok=True)
    with open(os.path.join(kodi.TEMP_DIR, 'abcdefghijk.subs.json'), 'w', encoding='utf-8') as handle:
        json.dump({'ua': 'ua', 'urls': ['https://evil.example/sub.vtt', 'http://127.0.0.1/x', 42]}, handle)
    called = []
    monkeypatch.setattr(http, 'request', lambda url, **kwargs: called.append(url) or (200, b'WEBVTT\n'))
    for idx in (0, 1, 2, -1):
        assert service._subtitle('abcdefghijk', idx, 'vtt') == b'WEBVTT\n\n'
    assert called == []


def test_avatar_redirect_rejects_non_image_and_normalizes_protocol_relative(httpd, monkeypatch):
    import http.client

    from resources.lib.youtube import art
    assert httpd.start(free_port())

    for idx, (avatar, expected_status, expected_location) in enumerate((
        ('//yt3.ggpht.com/avatar', 302, 'https://yt3.ggpht.com/avatar'),
        ('https://evil.example/avatar', 502, None),
        ('https://yt3.ggpht.com/a\r\nX-Evil: 1', 502, None),
    )):
        channel_id = 'UC' + chr(ord('b') + idx) * 22
        monkeypatch.setattr(art, 'about_art_fetcher',
                            lambda priority=None, addr=avatar: (lambda cid: {'banner': '', 'avatar': addr}))
        conn = http.client.HTTPConnection('127.0.0.1', httpd.port, timeout=5)
        conn.request('GET', art.AVATAR_PATH + channel_id)
        resp = conn.getresponse()
        assert resp.status == expected_status
        if expected_location is not None:
            assert resp.headers['Location'] == expected_location
        conn.close()
