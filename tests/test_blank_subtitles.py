"""A video without captions still gets a subtitle track, an empty one (see router._blank_subtitles)."""
import xbmcgui

from resources.lib.youtube import http, router, service

VIDEO = 'abcdefghijk'
CAPTIONS = {'url': 'https://www.youtube.com/api/timedtext?v=x', 'lang': 'en', 'label': 'English'}
BLANK = 'http://127.0.0.1:61152/sub/%s/0.vtt' % VIDEO


def manifest_tracks(monkeypatch, captions, port='61152'):
    """The subtitle tracks the video's manifest is built with."""
    built = []
    xbmcgui.Window(10000).setProperty(http.PORT_PROPERTY, port)
    monkeypatch.setattr(router, '_subtitles', lambda resp, hl: [dict(track) for track in captions])
    monkeypatch.setattr(router, '_rate_kind', lambda resp, ua: None)
    monkeypatch.setattr(router.mpd, 'build', lambda resp, **kwargs: built.extend(kwargs['subtitles']))
    router.Plugin([router.BASE_URL + 'play/', '1', '?v=' + VIDEO])._serve_manifest(VIDEO, {}, 'agent')
    return built


def test_a_video_with_captions_keeps_them(monkeypatch):
    assert [t['lang'] for t in manifest_tracks(monkeypatch, [CAPTIONS])] == ['en']


def test_a_video_without_captions_gets_an_empty_track(monkeypatch):
    assert [(t['lang'], t['url']) for t in manifest_tracks(monkeypatch, [])] == [('und', BLANK)]


def test_no_track_is_added_without_the_local_server(monkeypatch):
    assert manifest_tracks(monkeypatch, [], port='') == []


def test_the_empty_track_is_served_without_asking_youtube(monkeypatch):
    manifest_tracks(monkeypatch, [CAPTIONS])  # an earlier play with captions leaves their address behind
    manifest_tracks(monkeypatch, [])

    def refuse(*args, **kwargs):
        raise AssertionError('asked YouTube for a subtitle')
    monkeypatch.setattr(service.http, 'request', refuse)
    assert service._subtitle(VIDEO, 0) == b'WEBVTT\n\n'
