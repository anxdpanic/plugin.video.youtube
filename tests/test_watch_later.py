import pytest
import xbmc
import xbmcaddon

from resources.lib.youtube import history, http, innertube, watch_later

PATH = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'


class FakeApi:
    def __init__(self, fail=False):
        self.fail = fail
        self.removed = []

    def remove_from_playlist(self, playlist_id, video_id):
        if self.fail:
            raise http.HTTPError(500, b'', 'browse/edit_playlist')
        self.removed.append((playlist_id, video_id))
        return {}


@pytest.fixture
def signed_in(monkeypatch):
    monkeypatch.setattr(innertube.InnerTube, 'signed_in', staticmethod(lambda: True))


@pytest.fixture
def removed(monkeypatch):
    """Run removals straight away against a fake API, and collect them."""
    api = FakeApi()
    monkeypatch.setattr(watch_later.threading, 'Thread', lambda target, args, name, daemon: type(
        'T', (), {'start': lambda self: target(*args, api=api)})())
    return api.removed


def test_a_watched_video_leaves_watch_later(signed_in, removed):
    xbmcaddon.SETTINGS['watch_later_autoremove'] = True
    watch_later.after_playback('abcdefghijk', 80)
    assert removed == [('WL', 'abcdefghijk')]


@pytest.mark.parametrize('percent', [0, 79])
def test_a_video_stopped_early_stays(signed_in, removed, percent):
    xbmcaddon.SETTINGS['watch_later_autoremove'] = True
    watch_later.after_playback('abcdefghijk', percent)
    assert removed == []


def test_the_threshold_follows_the_watched_setting(signed_in, removed):
    xbmcaddon.SETTINGS.update({'watch_later_autoremove': True, 'watched_threshold': 50})
    watch_later.after_playback('abcdefghijk', 50)
    assert removed == [('WL', 'abcdefghijk')]


def test_nothing_is_removed_when_turned_off(signed_in, removed):
    xbmcaddon.SETTINGS['watch_later_autoremove'] = False
    watch_later.after_playback('abcdefghijk', 100)
    assert removed == []


def test_nothing_is_removed_signed_out(monkeypatch, removed):
    monkeypatch.setattr(innertube.InnerTube, 'signed_in', staticmethod(lambda: False))
    xbmcaddon.SETTINGS['watch_later_autoremove'] = True
    watch_later.after_playback('abcdefghijk', 100)
    assert removed == []


def test_a_failed_removal_is_only_logged():
    watch_later.remove('abcdefghijk', FakeApi(fail=True))  # no exception, no notification


def _tracker(monkeypatch, total=600.0):
    monkeypatch.setattr(history.Tracker, '_begin', lambda self, claimed, position: None)
    watched = []
    tracker = history.Tracker(stats=lambda video_id: None, watched=lambda *args: watched.append(args))
    monkeypatch.setattr(xbmc.Player, 'PLAYING', PATH)
    monkeypatch.setattr(xbmc.Player, 'TIME', 0.0)
    monkeypatch.setattr(xbmc.Player, 'TOTAL', total)
    history.publish('abcdefghijk', PATH, report=False)
    tracker.onAVStarted()
    return tracker, watched


def test_tracker_reports_how_far_a_stopped_video_got(monkeypatch):
    tracker, watched = _tracker(monkeypatch)
    monkeypatch.setattr(xbmc.Player, 'TIME', 300.0)
    tracker.tick()
    monkeypatch.setattr(xbmc.Player, 'PLAYING', '')  # the player has let go by the time it says so
    tracker.onPlayBackStopped()
    assert watched == [('abcdefghijk', 50)]


def test_tracker_counts_a_video_played_to_the_end_as_watched(monkeypatch):
    tracker, watched = _tracker(monkeypatch)
    monkeypatch.setattr(xbmc.Player, 'TIME', 300.0)
    tracker.tick()
    tracker.onPlayBackEnded()
    assert watched == [('abcdefghijk', 100)]


def test_tracker_reports_nothing_watched_for_an_unknown_length(monkeypatch):
    tracker, watched = _tracker(monkeypatch, total=0.0)
    monkeypatch.setattr(xbmc.Player, 'TIME', 300.0)
    tracker.tick()
    tracker.onPlayBackStopped()
    assert watched == [('abcdefghijk', 0)]


def test_the_next_video_starts_from_nothing_watched(monkeypatch):
    tracker, watched = _tracker(monkeypatch)
    monkeypatch.setattr(xbmc.Player, 'TIME', 590.0)
    tracker.tick()
    nxt = 'http://127.0.0.1:1/mpd/bcdefghijkl.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', nxt)
    monkeypatch.setattr(xbmc.Player, 'TIME', 0.0)
    history.publish('bcdefghijkl', nxt, report=False)
    tracker.onAVStarted()
    tracker.onPlayBackStopped()
    assert watched == [('abcdefghijk', 100), ('bcdefghijkl', 0)]
