"""Experimental playback through inputstream.sabr (see sabr.py)."""
import urllib.parse

import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
from test_mpd import fmt

from resources.lib.youtube import innertube, mpd, router, sabr, service

ANDROID = next(c for c in innertube.PLAYER_CLIENTS if c['key'] == 'android')
FORMATS = [
    fmt(160, 'video/mp4; codecs="avc1.4d400c"', 144, bitrate=100000, lastModified='11'),
    fmt(136, 'video/mp4; codecs="avc1.4d401f"', 720, bitrate=1000000, lastModified='12'),
    fmt(247, 'video/webm; codecs="vp9"', 720, bitrate=900000, lastModified='13'),
    fmt(137, 'video/mp4; codecs="avc1.640028"', 1080, bitrate=2500000, lastModified='14'),
    fmt(337, 'video/webm; codecs="vp09.02.51.10.01.09.16.09.00"', 2160, hdr=True, bitrate=15000000,
        lastModified='15'),
    fmt(597, 'video/mp4; codecs="avc1.4d400b"', 144, bitrate=50000, lastModified='16'),
    fmt(140, 'audio/mp4; codecs="mp4a.40.2"', audioChannels=2, bitrate=130000, lastModified='21'),
    fmt(251, 'audio/webm; codecs="opus"', audioChannels=2, bitrate=140000, lastModified='22'),
    fmt(599, 'audio/mp4; codecs="mp4a.40.5"', audioChannels=2, bitrate=30000, lastModified='23'),
]
SABR_URL = 'https://rr1.googlevideo.com/videoplayback?sabr=1'
RESP = {
    'streamingData': {'adaptiveFormats': FORMATS, 'serverAbrStreamingUrl': SABR_URL},
    'playerConfig': {'mediaCommonConfig': {'mediaUstreamerRequestConfig': {
        'videoPlaybackUstreamerConfig': 'Q09ORklH'}}},
    'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T', 'lengthSeconds': '60'},
}


def itags(formats):
    return [f['itag'] for f in formats]


def test_formats_without_a_direct_address_are_offered():
    """The TV player's formats carry no URL: SABR needs none, where a DASH manifest does."""
    addressless = [{k: v for k, v in f.items() if k != 'url'} for f in FORMATS]
    assert itags(sabr.videos(addressless)) == itags(sabr.videos(FORMATS))
    assert itags(sabr.audios(addressless)) == itags(sabr.audios(FORMATS))
    assert mpd.select_video(addressless) == [] and mpd.select_audio(addressless) == []


def test_formats_sabr_refuses_are_left_out():
    assert 597 not in itags(sabr.videos(FORMATS)) and 599 not in itags(sabr.audios(FORMATS))


def test_videos_follow_the_quality_codec_and_hdr_settings():
    assert itags(sabr.videos(FORMATS)) == [160, 247, 136, 137, 337]  # lowest bitrate first
    assert itags(sabr.videos(FORMATS, max_height=1080, allow_hdr=False)) == [160, 247, 136, 137]
    assert itags(sabr.videos(FORMATS, codec='vp9')) == [247, 337]
    assert itags(sabr.videos(FORMATS, codec='av01')) == itags(sabr.videos(FORMATS))  # none offered: every codec


def test_playback_starts_at_720p_at_most():
    assert sabr.start_video(sabr.videos(FORMATS))['itag'] == 247  # the cheaper of the two 720p formats
    assert sabr.start_video(sabr.videos([FORMATS[3]]))['itag'] == 137  # nothing that short: the shortest


def dubbed(itag, track_id, name, default=False, **extra):
    track = {'id': track_id, 'displayName': name, 'audioIsDefault': default}
    return fmt(itag, 'audio/mp4; codecs="mp4a.40.2"', audioChannels=2, audioTrack=track, **extra)


TRACKS = [dubbed(140, 'en.4', 'English original', default=True, lastModified='1'),
          dubbed(140, 'de.3', 'German dubbed', lastModified='2')]


def test_audio_starts_on_the_original_or_kodis_language():
    assert sabr.start_audio(TRACKS)['audioTrack']['id'] == 'en.4'
    assert sabr.start_audio(TRACKS, audio_pref='kodi', ui_lang='de')['audioTrack']['id'] == 'de.3'
    assert sabr.start_audio(TRACKS, audio_pref='kodi', ui_lang='fr')['audioTrack']['id'] == 'en.4'


def test_audio_starts_in_the_preferred_codec():
    assert sabr.start_audio(sabr.audios(FORMATS), audio_codec='mp4a')['itag'] == 140
    assert sabr.start_audio(sabr.audios(FORMATS), audio_codec='opus')['itag'] == 251


def test_formats_are_named_as_inputstream_sabr_reads_them():
    assert sabr.format_id(dict(FORMATS[1], xtags='CgcKAnZiEgEx')) == '136:12:CgcKAnZiEgEx'
    assert sabr.video_entry(FORMATS[1]) == '136:12|1000000|1280|720'
    assert sabr.audio_entry(TRACKS[0]) == '140:1|en.4|en|do|English%20original|140000'
    assert sabr.audio_entry(TRACKS[1]) == '140:2|de.3|de|u|German%20dubbed|140000'
    assert sabr.audio_entry(FORMATS[6]) == '140:21|||||130000'  # a video with one track


def test_the_list_item_carries_what_inputstream_sabr_needs():
    videos, audios = sabr.videos(FORMATS), sabr.audios(FORMATS)
    li = sabr.list_item(RESP, ANDROID, videos, audios, videos[2], audios[0], 'http://127.0.0.1:1/sabr/x/android')
    props = {k[len('inputstream.sabr.'):]: v for k, v in li.properties.items() if k.startswith('inputstream.sabr.')}
    assert li.path == SABR_URL and li.properties['inputstream'] == 'inputstream.sabr'
    assert props == {
        'ustreamer_config': 'Q09ORklH', 'video_format': '136:12', 'audio_format': '140:21',
        'video_formats': ','.join(sabr.video_entry(f) for f in videos),
        'audio_tracks': ','.join(sabr.audio_entry(f) for f in audios),
        'client_name': '3', 'client_version': ANDROID['context']['clientVersion'], 'user_agent': ANDROID['ua'],
        'reload_url': 'http://127.0.0.1:1/sabr/x/android'}


def test_the_list_item_names_the_player_whose_n_to_solve():
    videos, audios = sabr.videos(FORMATS), sabr.audios(FORMATS)
    player = 'https://www.youtube.com/s/player/b6fad11a/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js'
    li = sabr.list_item(RESP, ANDROID, videos, audios, videos[2], audios[0], 'http://127.0.0.1:1/r', player)
    assert li.properties['inputstream.sabr.player_url'] == player


@pytest.mark.parametrize('version, solves', [('21.1.0', True), ('21.1.1~beta2', True), ('22.0.0', True),
                                             ('21.0.0', False), ('', False)])
def test_inputstream_sabr_solves_n_from_21_1(monkeypatch, version, solves):
    monkeypatch.setattr(xbmcaddon.Addon, 'getAddonInfo', lambda self, key: version if key == 'version' else '')
    assert sabr.solves_n() is solves


def test_no_list_item_without_a_sabr_address():
    resp = dict(RESP, streamingData={'adaptiveFormats': FORMATS})
    assert sabr.list_item(resp, ANDROID, FORMATS[:1], FORMATS[6:7], FORMATS[0], FORMATS[6], '') is None


def test_a_reload_answers_with_the_fresh_address():
    reply = urllib.parse.parse_qs(sabr.reload_reply(RESP))
    assert reply == {'url': [SABR_URL], 'ustreamer_config': ['Q09ORklH']}
    assert sabr.reload_reply({'streamingData': {}}) is None


class Api:
    hl = 'en'

    def player(self, video_id):
        return RESP, ANDROID

    def signed_in(self):
        return False


@pytest.fixture
def sabr_on(monkeypatch):
    xbmcaddon.SETTINGS[sabr.SETTING] = True
    monkeypatch.setitem(xbmc.CONDITIONS, 'System.AddonIsEnabled(inputstream.sabr)', True)


def play(monkeypatch, query=''):
    from resources.lib.youtube import http

    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '61152')
    plugin = router.Plugin(['plugin://plugin.video.youtube/play', '1', '?v=abcdefghijk' + query])
    plugin.api = Api()
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    return ok, li


def test_with_the_setting_a_video_plays_through_inputstream_sabr(monkeypatch, sabr_on):
    ok, li = play(monkeypatch)
    assert ok and li.path == SABR_URL and li.properties['inputstream'] == 'inputstream.sabr'
    assert li.properties['inputstream.sabr.reload_url'] == 'http://127.0.0.1:61152/sabr/abcdefghijk/android'
    assert li.label == 'T'


def test_its_captions_are_files_named_with_their_language(monkeypatch, sabr_on):
    resp = dict(RESP, captions={'playerCaptionsTracklistRenderer': {'captionTracks': [
        {'languageCode': 'de', 'name': {'simpleText': 'German'}, 'baseUrl': 'https://www.youtube.com/api/timedtext?v=x'}]}})
    monkeypatch.setattr(Api, 'player', lambda self, video_id: (resp, ANDROID))
    xbmcaddon.SETTINGS['subs_format'] = 'ttml'
    _, li = play(monkeypatch)
    assert li.subtitles[0] == 'http://127.0.0.1:61152/sub/abcdefghijk/0.de.vtt'
    assert all(sub.endswith('.vtt') for sub in li.subtitles)  # WebVTT, whatever the Subtitle format setting
    assert service.SUBTITLE.match('/sub/abcdefghijk/0.de.vtt').groups() == ('abcdefghijk', '0', 'vtt')


@pytest.mark.parametrize('why', ['setting off', 'not installed', 'choose', 'no sabr address'])
def test_otherwise_it_plays_with_inputstream_adaptive(monkeypatch, sabr_on, why):
    query = ''
    if why == 'setting off':
        xbmcaddon.SETTINGS[sabr.SETTING] = False
    elif why == 'not installed':
        monkeypatch.setitem(xbmc.CONDITIONS, 'System.AddonIsEnabled(inputstream.sabr)', False)
    elif why == 'choose':
        query = '&choose=1'
        monkeypatch.setattr(xbmcgui.Dialog, 'select', lambda self, heading, items, **kwargs: 0)
    else:
        monkeypatch.setattr(Api, 'player', lambda self, video_id: (
            dict(RESP, streamingData={'adaptiveFormats': FORMATS}), ANDROID))
    ok, li = play(monkeypatch, query)
    assert ok and li.properties['inputstream'] == 'inputstream.adaptive'


TV_PLAYER = 'https://www.youtube.com/s/player/b6fad11a/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js'
TV_SABR_URL = 'https://rr1.googlevideo.com/videoplayback?sabr=1&n=abc'
TV_RESP = dict(RESP, playabilityStatus={'status': 'OK'},
               streamingData={'adaptiveFormats': FORMATS, 'serverAbrStreamingUrl': TV_SABR_URL})


class RefusedApi(Api):
    """The app clients refuse the video (members only); the signed-in TV player answers with SABR."""
    tv_resp = TV_RESP

    def player(self, video_id):
        raise innertube.InnerTubeError('Join this channel', members_only=True)

    def signed_in(self):
        return True

    def player_tv(self, video_id, token=None):
        return self.tv_resp, TV_PLAYER


@pytest.fixture
def solves_n(monkeypatch):
    monkeypatch.setattr(sabr, 'solves_n', lambda: True)


def play_refused(monkeypatch, api=RefusedApi):
    from resources.lib.youtube import http

    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '61152')
    plugin = router.Plugin(['plugin://plugin.video.youtube/play', '1', '?v=abcdefghijk'])
    plugin.api = api()
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    return ok, li


def test_what_the_app_clients_refuse_plays_from_the_signed_in_tv_player(monkeypatch, sabr_on, solves_n):
    ok, li = play_refused(monkeypatch)
    assert ok and li.path == TV_SABR_URL and li.properties['inputstream'] == 'inputstream.sabr'
    assert li.properties['inputstream.sabr.player_url'] == TV_PLAYER
    assert li.properties['inputstream.sabr.client_name'] == str(innertube.TV['id'])
    assert li.properties['inputstream.sabr.reload_url'] == 'http://127.0.0.1:61152/sabr/abcdefghijk/tv'


def test_the_tv_fallback_needs_no_sabr_playback_setting(monkeypatch, sabr_on, solves_n):
    """It plays only what wouldn't play at all, so the experimental setting doesn't hold it back."""
    xbmcaddon.SETTINGS[sabr.SETTING] = False
    ok, li = play_refused(monkeypatch)
    assert ok and li.path == TV_SABR_URL and li.properties['inputstream'] == 'inputstream.sabr'
    assert li.properties['inputstream.sabr.player_url'] == TV_PLAYER


@pytest.mark.parametrize('why', ['signed out', 'old inputstream.sabr', 'not installed', 'tv refuses', 'live',
                                 'no sabr address'])
def test_otherwise_the_refusal_stands(monkeypatch, sabr_on, solves_n, why):
    class Refused(RefusedApi):
        pass
    if why == 'signed out':
        Refused.signed_in = lambda self: False
    elif why == 'old inputstream.sabr':
        monkeypatch.setattr(sabr, 'solves_n', lambda: False)
    elif why == 'not installed':
        monkeypatch.setitem(xbmc.CONDITIONS, 'System.AddonIsEnabled(inputstream.sabr)', False)
    elif why == 'tv refuses':
        Refused.tv_resp = dict(TV_RESP, playabilityStatus={'status': 'LOGIN_REQUIRED'})
    elif why == 'live':
        Refused.tv_resp = dict(TV_RESP, videoDetails=dict(RESP['videoDetails'], isLive=True))
    else:
        Refused.tv_resp = dict(TV_RESP, streamingData={'adaptiveFormats': FORMATS})
    ok, _ = play_refused(monkeypatch, Refused)
    assert not ok


def test_the_service_answers_a_reload_from_the_same_client(monkeypatch):
    asked = []

    def player_reload(self, video_id, client_key, token=None):
        asked.append((video_id, client_key, token))
        return RESP
    monkeypatch.setattr(innertube.InnerTube, 'player_reload', player_reload)
    replies = []

    class Handler:
        path = '/sabr/abcdefghijk/android?reason=requested&token=T1'

        def _reply(self, body, content_type):
            replies.append((body, content_type))

        def send_error(self, code):
            replies.append(code)
    service._Handler._reply_sabr_reload(Handler(), 'abcdefghijk', 'android')
    assert asked == [('abcdefghijk', 'android', 'T1')]
    assert replies == [(sabr.reload_reply(RESP).encode(), 'application/x-www-form-urlencoded')]


def test_a_reload_without_a_fresh_address_fails(monkeypatch):
    monkeypatch.setattr(innertube.InnerTube, 'player_reload', lambda self, *args: {'streamingData': {}})
    replies = []

    class Handler:
        path = '/sabr/abcdefghijk/android?reason=expired'

        def send_error(self, code):
            replies.append(code)
    service._Handler._reply_sabr_reload(Handler(), 'abcdefghijk', 'android')
    assert replies == [502]


def test_reload_asks_the_named_client_with_the_token(monkeypatch):
    sent = []
    monkeypatch.setattr(innertube.InnerTube, '_post', lambda self, endpoint, body, client, **kwargs: sent.append(
        (endpoint, body, client['key'], kwargs.get('use_auth'))) or {})
    api = innertube.InnerTube()
    api.player_reload('abcdefghijk', 'ios', 'T1')
    endpoint, body, key, use_auth = sent[0]
    assert (endpoint, key, use_auth) == ('player', 'ios', False)
    assert body['playbackContext']['reloadPlaybackContext'] == {'reloadPlaybackParams': {'token': 'T1'}}
    assert api.player_reload('abcdefghijk', 'web') is None  # only the player clients and the TV's
