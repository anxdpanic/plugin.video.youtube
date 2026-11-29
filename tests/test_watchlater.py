import xbmc

from resources.lib.youtube import http, innertube, kodi, watchlater


class Api:
    removed = []
    error = None

    def __init__(self, priority=None):
        pass

    def remove_from_playlist(self, playlist_id, video_id):
        if Api.error:
            raise Api.error
        Api.removed.append((playlist_id, video_id))


def test_remove_takes_the_video_off_and_refreshes_watch_later(monkeypatch):
    monkeypatch.setattr(innertube, 'InnerTube', Api)
    monkeypatch.setattr(Api, 'removed', [])
    pruned, builtins = [], []
    monkeypatch.setattr(kodi.Cache, 'prune', lambda max_age=86400: pruned.append(max_age))
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))

    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container.FolderPath', 'plugin://plugin.video.youtube/browse/?id=VLWL')
    watchlater.remove('abcdefghijk')
    assert Api.removed == [('WL', 'abcdefghijk')] and pruned == [0] and builtins == ['Container.Refresh']

    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container.FolderPath', 'plugin://plugin.video.youtube/')
    watchlater.remove('bbbbbbbbbbb')
    assert builtins == ['Container.Refresh']  # another listing is shown: nothing to refresh

    monkeypatch.setattr(Api, 'error', http.HTTPError(403))
    watchlater.remove('ccccccccccc')
    assert len(Api.removed) == 2 and pruned == [0, 0]


def test_after_watching_only_when_the_setting_is_on(monkeypatch):
    from xbmcaddon import SETTINGS
    started = []
    monkeypatch.setattr(watchlater.threading, 'Thread', lambda target, args, name, daemon: type(
        'T', (), {'start': lambda self: started.append(args)})())
    watchlater.after_watching('abcdefghijk')
    assert started == []
    SETTINGS['watch_later_remove_watched'] = True
    watchlater.after_watching('abcdefghijk')
    assert started == [('abcdefghijk',)]
