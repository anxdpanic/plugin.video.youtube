import xbmc
import xbmcaddon
import xbmcgui

from resources.lib.youtube import history, related

URL = 'plugin://plugin.video.youtube/related/?v=abcdefghijk'


class Quiet:
    """A monitor whose waits pass without Kodi shutting down, and count."""

    def __init__(self):
        self.waits = 0

    def waitForAbort(self, timeout=0):  # noqa: N802 (Kodi API)
        self.waits += 1
        return False


class StartsPlaying(xbmc.Player):
    """A player that starts something after `after` readings."""

    def __init__(self, after):
        self.readings = 0
        self.after = after

    def isPlaying(self):  # noqa: N802 (Kodi API)
        self.readings += 1
        return self.readings > self.after


def test_nothing_follows_waits_out_the_quiet_time():
    monitor = Quiet()
    assert related.nothing_follows(monitor, StartsPlaying(after=100))
    assert monitor.waits == related.QUIET_SECONDS / related.QUIET_STEP


def test_a_next_video_starting_means_something_follows():
    assert not related.nothing_follows(Quiet(), StartsPlaying(after=2))


def test_kodi_shutting_down_means_nothing_is_shown():
    assert not related.nothing_follows(xbmc.Monitor(), StartsPlaying(after=100))  # the stub's waits abort


def test_listing_url_is_the_plugins_related_route():
    assert related.listing_url('abcdefghijk') == URL


def test_shown_in_place_of_a_plugin_listing(monkeypatch):
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container.FolderPath', 'plugin://plugin.video.youtube/browse/?id=FEwhat_to_watch')
    monkeypatch.setattr(xbmc, 'BUILTINS', [])
    related.show('abcdefghijk')
    assert xbmc.BUILTINS == ['Container.Update(%s)' % URL]


def test_shown_in_the_videos_window_from_elsewhere(monkeypatch):
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container.FolderPath', 'videodb://movies/')
    monkeypatch.setattr(xbmc, 'BUILTINS', [])
    related.show('abcdefghijk')
    monkeypatch.setitem(xbmc.CONDITIONS, 'Window.IsMedia', False)  # the home screen, played from a widget
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container.FolderPath', 'plugin://plugin.video.youtube/')
    related.show('abcdefghijk')
    assert xbmc.BUILTINS == ['ActivateWindow(Videos,%s,return)' % URL] * 2


def test_service_shows_them_only_when_wanted_and_the_tv_interface_is_closed(monkeypatch):
    started = []
    monkeypatch.setattr(related.threading, 'Thread', lambda target, args, name, daemon: type(
        'T', (), {'start': lambda self: started.append(args)})())
    related.after_ending('abcdefghijk')
    assert started == []  # off by default
    xbmcaddon.SETTINGS['related_after_playback'] = True
    related.set_tv_open(True)
    try:
        related.after_ending('abcdefghijk')
        assert started == []  # the TV interface shows them itself
    finally:
        related.set_tv_open(False)
    assert xbmcgui.Window(10000).getProperty(related.TV_PROPERTY) == ''
    related.after_ending('abcdefghijk')
    assert started == [('abcdefghijk',)]


def test_tracker_reports_only_videos_played_to_the_end(monkeypatch):
    monkeypatch.setattr(history.Tracker, '_begin', lambda self, claimed, position: None)
    ended = []
    tracker = history.Tracker(stats=lambda video_id: None, ended=ended.append)
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    tracker.onPlayBackStopped()
    assert ended == []
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    tracker.onPlayBackEnded()
    assert ended == ['abcdefghijk']
    tracker.onPlayBackEnded()  # nothing of the plugin's playing
    assert ended == ['abcdefghijk']
