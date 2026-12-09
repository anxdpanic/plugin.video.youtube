import threading

import xbmcaddon
import xbmcplugin

from resources.lib.youtube import describe, descriptions, innertube, parser, router
from resources.lib.youtube.innertube import InnerTubeError


def details(video_id):
    return {'video_id': video_id, 'plot': 'About ' + video_id, 'date': '2023-05-01',
            'subscribers': '1M subscribers', 'likes': '1200', 'published': '2 years ago'}


def ids(count):
    return ['%011d' % n for n in range(count)]


def video(video_id, **extra):
    item = parser._item_base('video', 'Title ' + video_id, '', {'type': 'video', 'video_id': video_id})
    item.update(id=video_id, channel='Chan', views=10, published='1 day ago', duration=60, **extra)
    return item


def test_fetch_all_runs_in_parallel_and_saves_once(monkeypatch):
    gate = threading.Barrier(4, timeout=5)  # the first four only finish once all four run together
    saves = []

    def fetch(video_id):
        if int(video_id) < 4:
            gate.wait()
        return details(video_id)

    store = descriptions.Descriptions()
    real_save = store._save
    monkeypatch.setattr(store, '_save', lambda: saves.append(1) or real_save())
    assert describe.fetch_all(ids(20) + ids(2), store, fetch) == 20  # duplicates fetched once
    assert saves == [1]
    entry = descriptions.Descriptions().get('00000000003')
    assert entry['d'] == 'About 00000000003' and entry['s'] == '1M subscribers' and entry['w'] == 1


def test_failures_are_skipped_and_a_block_stops_the_rest(monkeypatch):
    calls = []

    def fetch(video_id):
        calls.append(video_id)
        if video_id == '00000000001':
            raise InnerTubeError('nope', 400)
        if video_id == '00000000002':
            raise InnerTubeError('held', 403, blocked=True)
        return details(video_id)

    monkeypatch.setattr(describe, 'WORKERS', 1)  # in order, so the block comes before the rest
    store = descriptions.Descriptions()
    assert describe.fetch_all(ids(6), store, fetch) == 1
    assert calls == ids(3)
    assert store.get('00000000001') is None


def test_listing_fetches_missing_descriptions_before_drawing(monkeypatch):
    xbmcaddon.SETTINGS['fetch_descriptions'] = True
    asked = []

    def fetch_all(video_ids, store, fetch=None):
        asked.append(list(video_ids))
        store.remember_all(details(v) for v in video_ids)
        return len(video_ids)

    monkeypatch.setattr(describe, 'fetch_all', fetch_all)
    descriptions.Descriptions().remember_details(details('00000000000'))
    items = [video(v) for v in ids(3)] + [video('upcomingxxx', upcoming='Premieres soon')]
    router.Plugin(['plugin://plugin.video.youtube/browse', '1', ''])._render_items(items)
    assert asked == [['00000000001', '00000000002']]  # known and upcoming videos are skipped
    plots = [li.tag.values['plot'] for _, li, _ in xbmcplugin.ITEMS]
    assert plots[2].endswith('About 00000000002')
    # The outline carries the same text: some views show it instead of the plot.
    assert [li.tag.values['plotoutline'] for _, li, _ in xbmcplugin.ITEMS] == plots


def test_listing_skips_fetching_when_turned_off(monkeypatch):
    xbmcaddon.SETTINGS['fetch_descriptions'] = False

    def fail(*args, **kwargs):
        raise AssertionError('fetched while turned off')

    monkeypatch.setattr(describe, 'fetch_all', fail)
    router.Plugin(['plugin://plugin.video.youtube/browse', '1', ''])._render_items([video('00000000001')])


def test_video_listings_use_videos_content():
    plugin = router.Plugin(['plugin://plugin.video.youtube/browse', '1', ''])
    plugin._finish_listing([{'kind': 'video'}, {'kind': 'video'}, {'kind': 'folder'}])
    assert xbmcplugin.CONTENT[-1] == 'videos'
    plugin._finish_listing([{'kind': 'folder'}, {'kind': 'folder'}, {'kind': 'video'}])
    assert xbmcplugin.CONTENT[-1] == 'files'


def test_watch_page_goes_to_the_apps_host(monkeypatch):
    sent = []
    monkeypatch.setattr(innertube.http, 'request_json', lambda url, **kw: sent.append(url) or {})
    api = innertube.InnerTube()
    monkeypatch.setattr(api, 'visitor_data', lambda refresh=False: 'V')
    api.watch_page('aqz-KE-bpKQ')
    assert sent == ['https://youtubei.googleapis.com/youtubei/v1/next?prettyPrint=false']


def test_videos_without_a_description_are_not_read_again():
    """Shorts often have no description; remembering that stops every visit reading them again."""
    store = descriptions.Descriptions()
    assert describe.fetch_all(['shortsxxxxx'], store, lambda v: dict(details(v), plot='')) == 1
    entry = descriptions.Descriptions().get('shortsxxxxx')
    assert entry['w'] == 1 and entry['d'] == '' and entry['s'] == '1M subscribers'


def test_a_read_keeps_the_upload_date_from_the_player(monkeypatch):
    """The watch page only says "3 months ago"; the date comes from a small player request."""
    monkeypatch.setattr(innertube.InnerTube, 'watch_page', lambda self, video_id: {})
    monkeypatch.setattr(innertube.InnerTube, '_post', lambda self, endpoint, body, client, **kw: {
        'microformat': {'playerMicroformatRenderer': {'publishDate': '2026-07-30T06:13:49-07:00'}}})
    store = descriptions.Descriptions()
    monkeypatch.setattr(store, '_save', lambda: None)
    monkeypatch.setattr(parser, 'video_details', lambda player, nxt: {'plot': 'd', 'date': '', 'published': ''})
    assert describe.fetch_all(['abcdefghijk'], store) == 1
    entry = store.get('abcdefghijk')
    assert entry['p'] == '2026-07-30' and entry['u'] == '2026-07-30T13:13:49Z' and entry['q'] == 1


def test_entries_kept_without_a_date_are_read_again_once():
    assert describe.wanted(None) and describe.wanted({'d': 'x'})
    assert describe.wanted({'w': 1, 'p': ''})  # read before dates were asked for
    assert not describe.wanted({'w': 1, 'p': '2026-07-30'})
    assert not describe.wanted({'w': 1, 'p': '', 'q': 1})  # asked, YouTube gave none


def test_utc_converts_youtube_times_for_kodi():
    assert describe.utc('2026-07-30T06:13:49-07:00') == '2026-07-30T13:13:49Z'
    assert describe.utc('2026-11-28T00:30:00+01:00') == '2026-11-27T23:30:00Z'
    assert describe.utc('') == describe.utc('2026-07-30') == describe.utc(None) == ''


def test_a_videos_channel_is_read_from_its_watch_page_once():
    """Go to channel on a tile that names no channel id (Home's rows): the watch page says it."""
    fetched = []

    def fetch(video_id):
        fetched.append(video_id)
        return dict(details(video_id), channel_id='UCchan')

    store = descriptions.Descriptions()
    assert describe.video_channel('aaaaaaaaaaa', store, fetch) == 'UCchan'
    assert describe.video_channel('aaaaaaaaaaa', store, fetch) == 'UCchan'  # kept: not read again
    assert fetched == ['aaaaaaaaaaa']


def test_a_videos_channel_is_empty_when_its_watch_page_fails():
    def fetch(video_id):
        raise InnerTubeError('down')

    assert describe.video_channel('aaaaaaaaaaa', descriptions.Descriptions(), fetch) == ''


def test_plugin_menus_always_offer_go_to_channel():
    """A tile without the channel's id still gets Go to channel; the id is looked up once it's chosen."""
    menu = router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', None)
    assert (('str30103', 'RunPlugin(%s)' % router.url_for('channel/of', v='aaaaaaaaaaa', title='Chan'))
            in menu)
    known = router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', 'UCchan')
    assert ('str30103', 'Container.Update(%s)' % router.url_for('browse', id='UCchan', title='Chan')) in known


def test_go_to_channel_reads_the_channel_then_opens_it(monkeypatch):
    import xbmc
    builtins = []
    monkeypatch.setattr(describe, 'video_channel', lambda video_id, store, fetch=None: 'UCchan')
    monkeypatch.setattr(xbmc, 'executebuiltin', builtins.append)
    router.Plugin(['plugin://plugin.video.youtube/channel/of', '-1', '?v=aaaaaaaaaaa&title=Chan']).dispatch()
    assert builtins == ['Container.Update(%s)' % router.url_for('browse', id='UCchan', title='Chan')]


def test_go_to_channel_says_so_when_the_channel_cant_be_found(monkeypatch):
    shown = []
    monkeypatch.setattr(describe, 'video_channel', lambda video_id, store, fetch=None: '')
    monkeypatch.setattr(router, '_notify', lambda message, error=False: shown.append((message, error)))
    router.Plugin(['plugin://plugin.video.youtube/channel/of', '-1', '?v=aaaaaaaaaaa']).dispatch()
    assert shown == [('str30366', True)]
