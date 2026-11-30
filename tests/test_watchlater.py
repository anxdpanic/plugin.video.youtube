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


def test_how_a_video_is_played_follows_the_settings():
    from xbmcaddon import SETTINGS
    assert watchlater.how(True) is False and watchlater.how(False) is False  # turned off
    SETTINGS['watch_later_remove_watched'] = True
    assert watchlater.how(True) is True and watchlater.how(False) is False
    SETTINGS['watch_later_remove_anywhere'] = True
    assert watchlater.how(True) is True and watchlater.how(False) == watchlater.CHECK
    SETTINGS['watch_later_remove_watched'] = False  # the sub-option does nothing on its own
    assert watchlater.how(False) is False


def test_a_video_played_from_elsewhere_is_looked_up_first(monkeypatch):
    from xbmcaddon import SETTINGS
    SETTINGS['watch_later_remove_watched'] = True
    targets = []
    monkeypatch.setattr(watchlater.threading, 'Thread', lambda target, args, name, daemon: type(
        'T', (), {'start': lambda self: targets.append((target, args))})())
    watchlater.after_watching('abcdefghijk', watchlater.CHECK)
    watchlater.after_watching('bbbbbbbbbbb', True)
    assert targets == [(watchlater.remove_if_listed, ('abcdefghijk',)), (watchlater.remove, ('bbbbbbbbbbb',))]


def _video(video_id):
    return {'kind': 'video', 'id': video_id, 'target': {'video_id': video_id}}


def _pages(monkeypatch, batches):
    """Watch later as pages of video ids, the first from its browse page and the rest from continuations;
    returns the page descriptions fetched."""
    fetched = []

    def page(index):
        token = 'c%d' % (index + 1) if index + 1 < len(batches) else None
        return {'header': None, 'tabs': [], 'continuation': None, 'message': '', 'shelves': [
            {'title': '', 'items': [_video(v) for v in batches[index]], 'continuation': token,
             'shorts': False, 'endpoint': None}]}

    def fetch(desc, use_cache=True):
        fetched.append(desc)
        return page(int(desc['ctoken'][1:]) if desc.get('ctoken') else 0)
    monkeypatch.setattr(watchlater.parser, 'parse_page', lambda resp: resp)
    return fetch, fetched


def test_watch_later_is_looked_through_page_by_page_until_the_video_turns_up(monkeypatch):
    fetch, fetched = _pages(monkeypatch, [['aaaaaaaaaaa'], ['bbbbbbbbbbb'], ['ccccccccccc']])
    assert any('bbbbbbbbbbb' in ids for ids in watchlater.video_ids(fetch))
    assert fetched == [{'ep': 'browse', 'id': 'VLWL'}, {'ep': 'browse', 'ctoken': 'c1'}]

    fetch, fetched = _pages(monkeypatch, [['aaaaaaaaaaa'], ['bbbbbbbbbbb'], ['ccccccccccc']])
    assert not any('zzzzzzzzzzz' in ids for ids in watchlater.video_ids(fetch, max_pages=2))
    assert len(fetched) == 2  # stops after max_pages


def test_remove_if_listed_only_removes_a_video_watch_later_holds(monkeypatch):
    fetch, _ = _pages(monkeypatch, [['aaaaaaaaaaa']])
    monkeypatch.setattr(watchlater.pages.Pages, 'fetch', lambda self, desc, use_cache=True: fetch(desc))
    monkeypatch.setattr(innertube, 'InnerTube', Api)
    monkeypatch.setattr(Api, 'removed', [])
    monkeypatch.setattr(Api, 'error', None)
    monkeypatch.setattr(kodi.Cache, 'prune', lambda max_age=86400: None)
    watchlater.remove_if_listed('zzzzzzzzzzz')
    assert Api.removed == []
    watchlater.remove_if_listed('aaaaaaaaaaa')
    assert Api.removed == [('WL', 'aaaaaaaaaaa')]


def test_a_failed_lookup_removes_nothing(monkeypatch):
    def fail(self, desc, use_cache=True):
        raise http.HTTPError(500, b'', 'browse')
    monkeypatch.setattr(watchlater.pages.Pages, 'fetch', fail)
    monkeypatch.setattr(innertube, 'InnerTube', Api)
    assert watchlater.listed('aaaaaaaaaaa') is False
