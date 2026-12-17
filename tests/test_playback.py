import json

import pytest
import xbmc
import xbmcgui

from resources.lib.youtube import playback, router


def started(playing, time):
    xbmc.Player.PLAYING, xbmc.Player.TIME = playing, time
    del xbmc.Player.SEEKS[:]
    playback.StartAt().onAVStarted()
    return list(xbmc.Player.SEEKS)


def test_seeks_the_requested_video_once():
    playback.request('abcdefghijk', '60')
    assert started('http://127.0.0.1:61152/mpd/abcdefghijk.mpd', 0.5) == [60.0]
    assert xbmcgui.Window(10000).getProperty(playback.PROPERTY) == ''
    assert started('http://127.0.0.1:61152/mpd/abcdefghijk.mpd', 0.5) == []


def test_other_videos_and_offsets_kodi_already_applied_are_left_alone():
    playback.request('abcdefghijk', 60)
    assert started('http://127.0.0.1:61152/mpd/zzzzzzzzzzz.mpd', 0.5) == []
    playback.request('abcdefghijk', 60)
    assert started('http://127.0.0.1:61152/mpd/abcdefghijk.mpd', 59.8) == []


def test_seeks_a_video_inputstream_sabr_plays(monkeypatch):
    """inputstream.sabr plays a googlevideo address, whose id= isn't the video's: the play URL Kodi was asked
    for names it."""
    sabr = 'https://rr2---sn-x.googlevideo.com/videoplayback?id=o-AHiIg312sZvE8Q&sabr=1'
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.Filenameandpath', 'plugin://plugin.video.youtube/play/?v=abcdefghijk&t=60')
    playback.request('abcdefghijk', '60')
    assert started(sabr, 0.0) == [60.0]
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.Filenameandpath', 'plugin://plugin.video.youtube/play/?v=zzzzzzzzzzz')
    playback.request('abcdefghijk', '60')
    assert started(sabr, 0.0) == []


LEGACY = 'plugin://plugin.video.youtube/play/?video_id=abcdefghijk'  # the path Kore asks Kodi to play


def resumed(monkeypatch, path=LEGACY, point=4154.2, time=0.5, playing='http://127.0.0.1:61152/mpd/abcdefghijk.mpd',
            offset='0.000000', percent=''):
    """Have Kodi report as started the item it was asked to play as `path`, with `point` as its resume point,
    and `offset` and `percent` as the start it was asked for; returns the seeks the service made."""
    item = xbmcgui.ListItem(path=path)
    item.getVideoInfoTag().setResumePoint(point, 9805.5)
    item.setProperty('StartOffset', offset)
    item.setProperty('StartPercent', percent)
    monkeypatch.setattr(xbmc.Player, 'ITEM', item)
    return started(playing, time)


def test_resumes_what_kodi_was_asked_to_play_from_its_resume_point_once(monkeypatch):
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch) == [4154.2]
    assert xbmcgui.Window(10000).getProperty(playback.PROPERTY) == ''
    assert resumed(monkeypatch) == []


def test_nothing_to_resume(monkeypatch):
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch, point=0.0) == []
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch, time=4153.0) == []  # Kodi started there already
    playback.request_resume(LEGACY)
    playback.forget()
    assert resumed(monkeypatch) == []


def test_resumes_only_the_path_asked_for(monkeypatch):
    """A .strm file holding the path has a resume point of its own, which Kodi offers when the file is picked:
    Play from beginning is then the viewer's choice."""
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch, path='/videos/abcdefghijk.strm') == []
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch, path='plugin://plugin.video.youtube/play/?v=abcdefghijk') == []


@pytest.mark.parametrize('start', [{'offset': '120.000000', 'time': 120.0}, {'percent': '50.000000'}])
def test_the_start_kodi_was_asked_for_wins_over_resuming(monkeypatch, start):
    """Player.Open's resume option as a time or a percentage: the item playing carries it."""
    playback.request_resume(LEGACY)
    assert resumed(monkeypatch, **start) == []


def test_a_video_to_resume_that_never_started_is_forgotten(monkeypatch):
    playback.request_resume(LEGACY)
    later = playback.time.time() + playback.RESUME_WAIT + 1
    monkeypatch.setattr(playback.time, 'time', lambda: later)
    assert resumed(monkeypatch) == []
    assert not xbmcgui.Window(10000).getProperty(playback.PROPERTY)


def test_resumes_a_video_inputstream_sabr_plays(monkeypatch):
    """Neither its googlevideo address nor a path of earlier versions names the video as v=."""
    playback.request_resume(LEGACY)
    sabr = 'https://rr2---sn-x.googlevideo.com/videoplayback?id=o-AHiIg312sZvE8Q&sabr=1'
    assert resumed(monkeypatch, playing=sabr) == [4154.2]


def test_no_resume_once_playback_ended(monkeypatch):
    playback.request_resume(LEGACY)
    monkeypatch.setattr(xbmc.Player, 'ITEM', None)  # Kodi plays nothing any more
    assert started('', 0.0) == []


def test_no_request_for_nothing_or_bad_values():
    for value in (None, '', 'x', 0):
        playback.request('abcdefghijk', value)
        assert xbmcgui.Window(10000).getProperty(playback.PROPERTY) == ''


def picked(monkeypatch, playing, audio_only=False):
    """Pick VIDEO, then have Kodi report `playing` as started; returns what the service asked Kodi to do."""
    monkeypatch.setattr(xbmc, 'BUILTINS', [])
    monkeypatch.setattr(xbmc.Player, 'PLAYING', playing)
    monkeypatch.setattr(xbmc.Player, 'AUDIO_ONLY', audio_only)
    playback.Fullscreen().onAVStarted()
    return xbmc.BUILTINS


VIDEO, OTHER = 'abcdefghijk', 'zzzzzzzzzzz'
FULL = ['ActivateWindow(fullscreenvideo)']


def manifest(video_id):
    return 'http://127.0.0.1:1/mpd/%s.mpd' % video_id


def test_the_picked_video_is_shown_full_screen_once(monkeypatch):
    playback.request_fullscreen(VIDEO)
    assert picked(monkeypatch, manifest(VIDEO)) == FULL
    assert picked(monkeypatch, manifest(VIDEO)) == []  # e.g. its streams starting again, after leaving full screen


def test_full_screen_waits_for_the_picked_video(monkeypatch):
    playback.request_fullscreen(VIDEO)
    assert picked(monkeypatch, manifest(OTHER)) == []
    assert picked(monkeypatch, manifest(VIDEO)) == FULL


def test_videos_nobody_picked_stay_where_they_are(monkeypatch):
    assert picked(monkeypatch, manifest(VIDEO)) == []


def test_a_pick_that_never_started_is_forgotten(monkeypatch):
    playback.request_fullscreen(VIDEO)
    later = playback.time.time() + playback.FULLSCREEN_WAIT + 1
    monkeypatch.setattr(playback.time, 'time', lambda: later)
    assert picked(monkeypatch, manifest(VIDEO)) == []
    assert not xbmcgui.Window(10000).getProperty(playback.FULLSCREEN_PROPERTY)


def test_audio_only_playback_brings_up_no_video_window(monkeypatch):
    playback.request_fullscreen(VIDEO)
    assert picked(monkeypatch, manifest(VIDEO), audio_only=True) == []


@pytest.mark.parametrize('position', [0, 1])
def test_starting_a_playlist_asks_for_the_video_it_starts_at(position):
    videos = [(video_id, video_id, '') for video_id in (OTHER, VIDEO)]
    router.Plugin._play_videos((entry for entry in videos), position)
    wanted = json.loads(xbmcgui.Window(10000).getProperty(playback.FULLSCREEN_PROPERTY))
    assert wanted['v'] == videos[position][0]


@pytest.mark.parametrize('streams, language, index', [
    (['fra', 'eng', 'eng'], 'eng', 1),  # the first in Kodi's language
    (['fra', 'deu'], 'eng', 0),  # none in it: the first
    ([], 'eng', None),  # none at all
])
def test_subtitle_index(streams, language, index):
    assert playback.subtitle_index(streams, language) == index


def _subtitles_started(monkeypatch, playing, enabled, asked=''):
    import xbmcaddon

    monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.Filenameandpath', asked or playing)
    monkeypatch.setitem(xbmcaddon.SETTINGS, playback.SUBTITLES_SETTING, enabled)
    monkeypatch.setattr(xbmc.Player, 'PLAYING', playing)
    monkeypatch.setattr(xbmc, 'convertLanguage', lambda code, fmt: {'en': 'eng'}.get(code, code), raising=False)
    calls = []
    monkeypatch.setattr(xbmc.Player, 'getAvailableSubtitleStreams', lambda self: ['fra', 'eng'], raising=False)
    monkeypatch.setattr(xbmc.Player, 'setSubtitleStream', lambda self, i: calls.append(('stream', i)), raising=False)
    monkeypatch.setattr(xbmc.Player, 'showSubtitles', lambda self, on: calls.append(('show', on)), raising=False)
    playback.SubtitlesOn().onAVStarted()
    return calls


def test_subtitles_are_turned_on_for_the_add_ons_videos_when_the_setting_says(monkeypatch):
    own = 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd'
    assert _subtitles_started(monkeypatch, own, True) == [('stream', 1), ('show', True)]
    assert _subtitles_started(monkeypatch, own, False) == []
    assert _subtitles_started(monkeypatch, '/storage/videos/film.mkv', True) == []  # not the add-on's


def test_subtitles_are_turned_on_for_the_add_ons_videos_inputstream_sabr_plays(monkeypatch):
    sabr = 'https://rr2---sn-x.googlevideo.com/videoplayback?id=o-AHiIg312sZvE8Q&sabr=1'
    asked = 'plugin://plugin.video.youtube/play/?v=abcdefghijk&t=60'
    assert _subtitles_started(monkeypatch, sabr, True, asked) == [('stream', 1), ('show', True)]
    assert _subtitles_started(monkeypatch, sabr, False, asked) == []
    other = 'plugin://plugin.video.other/play/?v=abcdefghijk'
    assert _subtitles_started(monkeypatch, sabr, True, other) == []  # not the add-on's
