"""Live streams as DASH with the last hours to rewind (see livedash)."""
import os
import re
import stat

import pytest
import xbmcaddon
import xbmcplugin

from resources.lib.youtube import livedash

MASTER = 'https://manifest.googlevideo.com/api/manifest/hls_variant/id/x.1/file/index.m3u8'
VARIANT = 'https://manifest.googlevideo.com/api/manifest/hls_playlist/id/x.1/itag/96/index.m3u8'
VIDEO_URL = 'https://rr1---sn-x.googlevideo.com/videoplayback?expire=1&id=x.1&itag=137'
FORMATS = [
    {'itag': 137, 'mimeType': 'video/mp4; codecs="avc1.640028"', 'bitrate': 4200000, 'width': 1920,
     'height': 1080, 'fps': 30, 'url': VIDEO_URL, 'targetDurationSec': 5, 'maxDvrDurationSec': 43200},
    {'itag': 248, 'mimeType': 'video/webm; codecs="vp9"', 'bitrate': 3000000, 'width': 1920, 'height': 1080,
     'url': 'https://rr1---sn-x.googlevideo.com/videoplayback?itag=248', 'targetDurationSec': 5},
    {'itag': 140, 'mimeType': 'audio/mp4; codecs="mp4a.40.2"', 'bitrate': 144000,
     'url': 'https://rr1---sn-x.googlevideo.com/videoplayback?itag=140', 'targetDurationSec': 5},
    {'itag': 139, 'mimeType': 'audio/mp4; codecs="mp4a.40.5"', 'bitrate': 64000, 'targetDurationSec': 5},
]
RESP = {'streamingData': {'adaptiveFormats': FORMATS, 'hlsManifestUrl': MASTER},
        'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
PLAYLIST = '#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1000\n' + ''.join('#EXTINF:5.0,\nseg%d.ts\n' % i for i in range(6))


def test_only_mp4_formats_with_addresses_are_kept():
    assert [(f['itag'], f['kind']) for f in livedash.formats(RESP)] == [(137, 'video'), (140, 'audio')]


def test_the_newest_segment_is_read_from_the_variant_playlist():
    assert livedash.newest_segment(PLAYLIST) == 1005
    assert livedash.newest_segment('#EXTM3U\n') is None
    assert livedash.first_variant('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n%s\n' % VARIANT) == VARIANT


def test_the_clock_puts_the_newest_segment_at_now_with_up_to_four_hours_behind_it():
    state = livedash.state_for(RESP, 5000, now=100000)
    assert state['segment'] == 5 and state['window'] == livedash.MAX_WINDOW  # YouTube keeps 12 h
    assert state['first'] == 5000 - livedash.MAX_WINDOW // 5 + 1
    assert state['start'] + (5000 - state['first'] + 1) * 5 == 100000  # segment 5000 ends now
    short = dict(RESP, streamingData=dict(RESP['streamingData'], adaptiveFormats=[
        dict(FORMATS[0], maxDvrDurationSec=1800)]))
    assert livedash.state_for(short, 5000, now=100000)['window'] == 1800


def test_a_stream_younger_than_the_window_reaches_back_to_its_start():
    # Two hours in, with 5 s segments: 1440 segments, numbered 0 to 1439.
    state = livedash.state_for(RESP, 1439, now=100000)
    assert state['first'] == 0
    assert state['window'] == 1440 * 5
    assert state['start'] == 100000 - 1440 * 5  # segment 0 began when the stream did
    assert 'startNumber="0"' in livedash.manifest(state, now=100000)
    assert 'timeShiftBufferDepth="PT7200S"' in livedash.manifest(state, now=100000)


def test_a_young_streams_window_grows_as_it_goes_on_and_keeps_its_start():
    """#1741: the window stayed as long as the stream was old when opened, and slid, losing the start."""
    state = livedash.state_for(RESP, 1439, now=100000)  # two hours in
    later = livedash.manifest(state, now=100000 + 600)
    assert 'timeShiftBufferDepth="PT7800S"' in later
    assert 'startNumber="0" timescale="1"><SegmentTimeline><S t="0" d="5" r="1559"/>' in later


def test_past_the_window_the_oldest_segments_drop_and_the_rest_keep_their_times():
    state = livedash.state_for(RESP, 5000, now=100000)  # four hours kept
    later = livedash.manifest(state, now=100000 + 60)
    assert 'timeShiftBufferDepth="PT14400S"' in later
    assert '<S t="60" d="5" r="2879"/>' in later and 'startNumber="%d"' % (state['first'] + 12) in later
    assert livedash.listed(state, 100000 + 60) == (state['first'] + 12, 12, 2880)


def test_the_manifest_asks_to_be_read_again_for_new_segments():
    mpd = livedash.manifest(livedash.state_for(RESP, 5000, now=100000), now=100000)
    assert 'minimumUpdatePeriod="PT%dS"' % livedash.UPDATE in mpd and livedash.UPDATE <= 10


def test_the_manifest_numbers_each_streams_segments_as_youtube_does():
    state = livedash.state_for(RESP, 5000, now=100000)
    mpd = livedash.manifest(state, now=100000)
    assert 'type="dynamic"' in mpd and 'timeShiftBufferDepth="PT14400S"' in mpd
    assert 'availabilityStartTime="1970-01-01T23:46:40Z"' in mpd  # 100000 - 14400 seconds
    assert mpd.count('<SegmentTemplate ') == 2
    assert 'media="%s&amp;sq=$Number$"' % VIDEO_URL.replace('&', '&amp;') in mpd
    assert 'startNumber="%d" timescale="1"><SegmentTimeline><S t="0" d="5" r="2879"/>' % state['first'] in mpd
    assert re.search(r'<AdaptationSet id="0" mimeType="video/mp4"[^>]*>\s*<Representation id="137" '
                     r'codecs="avc1.640028" bandwidth="4200000" width="1920" height="1080"', mpd)
    assert '<Representation id="140" codecs="mp4a.40.2"' in mpd


def reads(answers):
    """Stand-in for http.request: each address's body."""
    def request(url, headers=None, **kwargs):
        return 200, answers[url].encode('utf-8')
    return request


def test_prepare_keeps_the_state_and_returns_the_services_address(monkeypatch):
    monkeypatch.setattr(livedash.http, 'request', reads({
        MASTER: '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n%s\n' % VARIANT, VARIANT: PLAYLIST}))
    path = livedash.prepare('abcdefghijk', RESP, 'Android UA', '61152', now=100000)
    assert path == 'http://127.0.0.1:61152/live/abcdefghijk.mpd'
    assert livedash.kept('abcdefghijk')['first'] == 0  # 1006 segments of 5 s: younger than the window


def test_prepare_gives_up_without_formats_or_a_playlist(monkeypatch):
    def offline(url, **kwargs):
        raise livedash.http.HTTPError(0, b'', url)
    monkeypatch.setattr(livedash.http, 'request', offline)
    assert livedash.prepare('abcdefghijk', RESP, 'Android UA', '61152') is None
    no_formats = {'streamingData': {'hlsManifestUrl': MASTER}}
    assert livedash.prepare('abcdefghijk', no_formats, 'Android UA', '61152') is None


def test_serving_renews_the_addresses_only_when_they_are_old():
    state = livedash.state_for(RESP, 5000, now=100000)
    livedash.keep('abcdefghijk', state)
    asked = []
    newer = dict(RESP, streamingData=dict(RESP['streamingData'], adaptiveFormats=[
        dict(FORMATS[0], url=VIDEO_URL.replace('expire=1', 'expire=2'))]))

    def ask(video_id):
        asked.append(video_id)
        return newer
    assert 'expire=1' in livedash.serve('abcdefghijk', ask, now=100000 + 60)
    assert asked == []
    mpd = livedash.serve('abcdefghijk', ask, now=100000 + livedash.REFRESH)
    assert asked == ['abcdefghijk'] and 'expire=2' in mpd and 'expire=1' not in mpd
    assert 'startNumber="%d"' % livedash.listed(state, 100000 + livedash.REFRESH)[0] in mpd  # the clock stays


def test_serving_keeps_the_old_addresses_when_asking_again_fails():
    livedash.keep('abcdefghijk', livedash.state_for(RESP, 5000, now=100000))
    assert 'expire=1' in livedash.serve('abcdefghijk', lambda video_id: None, now=100000 + livedash.REFRESH)


def test_nothing_kept_is_nothing_served():
    assert livedash.serve('zzzzzzzzzzz', lambda video_id: None) is None


class AndroidApi:
    """A live stream as an Apple client gives it, and what the Android client answers."""
    hl = 'en'

    def __init__(self, android=RESP):
        self.android = android
        self.asked = []

    def player(self, video_id):
        return ({'streamingData': {'hlsManifestUrl': MASTER}, 'videoDetails': {'videoId': video_id, 'isLive': True}},
                {'key': 'visionos', 'ua': 'Apple UA/1.0'})

    def player_as(self, video_id, client_key):
        self.asked.append(client_key)
        return self.android, {'key': client_key, 'ua': 'Android UA/1.0'}

    def signed_in(self):
        return False


def play_live(monkeypatch, api, setting=livedash.DASH, relay=False, query=''):
    from test_router import play

    from resources.lib.youtube import router
    monkeypatch.setitem(xbmcaddon.SETTINGS, livedash.SETTING, setting)
    monkeypatch.setattr(router.relay, 'enabled', lambda: relay)
    monkeypatch.setattr(livedash, 'read_newest', lambda url, ua: 5000)
    xbmcplugin.RESOLVED.clear()
    return play(api, monkeypatch, query=query)


def test_with_dash_chosen_a_live_stream_plays_the_services_manifest(monkeypatch):
    api = AndroidApi()
    ok, li = play_live(monkeypatch, api)
    assert ok and li.path == 'http://127.0.0.1:50152/live/abcdefghijk.mpd' and li.mime == 'application/dash+xml'
    assert api.asked == ['android']
    assert li.properties['inputstream.adaptive.stream_headers'] == 'User-Agent=Android%20UA/1.0'
    assert li.properties['inputstream.adaptive.stream_selection_type'] == 'fixed-res'


def test_play_from_start_plays_from_the_start_of_the_window(monkeypatch):
    ok, li = play_live(monkeypatch, AndroidApi(), query='&from_start=1')
    assert ok and li.properties['inputstream.adaptive.play_timeshift_buffer'] == 'true'


def test_hls_stays_the_default(monkeypatch):
    api = AndroidApi()
    ok, li = play_live(monkeypatch, api, setting=livedash.HLS)
    assert ok and li.mime == 'application/vnd.apple.mpegurl' and api.asked == []


def test_hls_plays_when_dash_cant_be_set_up(monkeypatch):
    for api, relay in ((AndroidApi(android=None), False), (AndroidApi(), True)):
        ok, li = play_live(monkeypatch, api, relay=relay)
        assert ok and li.mime == 'application/vnd.apple.mpegurl'


def test_read_newest_rejects_disallowed_hls_and_variant_urls(monkeypatch):
    seen = []

    def fake_request(url, **kwargs):
        seen.append(url)
        return 200, b'#EXTM3U\nhttps://evil.example/variant.m3u8\n'

    monkeypatch.setattr(livedash.http, 'request', fake_request)
    assert livedash.read_newest('https://evil.example/master.m3u8', 'UA') is None
    assert seen == []
    assert livedash.read_newest(MASTER, 'UA') is None
    assert seen == [MASTER]


def test_keep_writes_owner_only_permissions_and_representation_coerces_itag():
    livedash.keep('abcdefghijk', livedash.state_for(RESP, 5000, now=100000))
    if os.name == 'posix':
        assert stat.S_IMODE(os.lstat(livedash._state_file('abcdefghijk')).st_mode) == 0o600
    bad_fmt = dict(livedash.formats(RESP)[0], itag='137" evil="1')
    with pytest.raises(ValueError):
        livedash._representation(bad_fmt, 1, 0, 1, 5)
