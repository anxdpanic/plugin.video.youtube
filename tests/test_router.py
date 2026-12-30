import json
import re
import urllib.parse

import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib.youtube import pages, parser, playback, router


def run(path, query=''):
    plugin = router.Plugin(['plugin://plugin.video.youtube/' + path, '1', query])
    return plugin


def test_url_for_drops_empty_params():
    assert router.url_for('browse', id='FEtopics', params=None) == 'plugin://plugin.video.youtube/browse/?id=FEtopics'


def test_route_without_required_params_shows_main_menu(monkeypatch):
    """Kodi can open plugin://.../browse/ when it loses history; that must not hit the API."""
    calls = []
    monkeypatch.setattr(router.Plugin, 'root', lambda self: calls.append('root'))
    monkeypatch.setattr(router.Plugin, 'browse', lambda self: calls.append('browse'))
    run('browse/').dispatch()
    assert calls == ['root']


def test_unknown_route_ends_directory_unsuccessfully():
    run('nope').dispatch()
    assert xbmcplugin.ENDED == [False]


def guide_entries():
    return [
        {'id': 'search', 'title': 'Search', 'target': {'type': 'search', 'query': ''}, 'thumb': '', 'channel': False},
        {'id': 'FEtopics', 'title': 'Home', 'target': {'type': 'browse', 'browse_id': 'FEtopics'},
         'thumb': '', 'channel': False},
        {'id': 'shorts', 'title': 'Shorts', 'target': {'type': 'video', 'short': True, 'params': 'CA8='},
         'thumb': '', 'channel': False},
        {'id': 'UCgrian', 'title': 'Grian', 'target': {'type': 'browse', 'browse_id': 'UCgrian'},
         'thumb': 'x', 'channel': True},
    ]


def test_menu_customisation_order_hidden_pinned_and_shorts(monkeypatch):
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    plugin = run('')
    plugin._save_state({'menu': {'order': ['FEtopics', 'search'], 'hidden': ['search'],
                                 'pinned': [{'id': 'UCpinned', 'title': 'Pinned', 'thumb': ''}]}})
    entries, channels = plugin.menu_entries()
    assert [e['id'] for e in entries] == ['FEtopics', 'shorts', 'local_subscriptions', 'favourites', 'UCpinned']
    assert [c['id'] for c in channels] == ['UCgrian']
    xbmcaddon.SETTINGS['hide_shorts'] = True
    entries, _ = plugin.menu_entries()
    assert 'shorts' not in [e['id'] for e in entries]
    every, _ = plugin.menu_entries(include_hidden=True)
    assert 'search' in [e['id'] for e in every]


def library_tile(title, browse_id, params):
    """A tile of Library's Featured row: kind 'channel', leading to a page picked by its params."""
    item = parser._item_base('channel', title, 'https://i.ytimg.com/thumb.jpg',
                             {'type': 'browse', 'browse_id': browse_id, 'params': params})
    item['id'] = browse_id
    return item


def test_pinned_library_tile_keeps_its_params(monkeypatch):
    """Watch later in Library's Featured row is FEmy_youtube with params cAc=; without them it isn't Watch later."""
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    menu = router._folder_menu(library_tile('Watch later', 'FEmy_youtube', 'cAc='))
    pin_action = next(action for _, action in menu if 'pin/?' in action)
    pin_url = pin_action[len('RunPlugin('):-1]
    path, query = pin_url.split('?', 1)
    run(path.rstrip('/').rsplit('/', 1)[1], '?' + query).dispatch()
    entries, _ = run('').menu_entries()
    pinned = next(e for e in entries if e['id'] == 'FEmy_youtube')
    assert pinned['title'] == 'Watch later'
    assert pinned['target'] == {'type': 'browse', 'browse_id': 'FEmy_youtube', 'params': 'cAc='}
    xbmcplugin.ITEMS[:] = []
    run('')._add_menu_entry(pinned)
    url, li, folder = xbmcplugin.ITEMS[-1]
    assert folder and urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['params'] == ['cAc=']
    assert any('unpin/?' in action for _, action in li.context_menu)


def video(video_id, watched=0, short=False):
    item = parser._item_base('video', video_id, '', {'type': 'video', 'video_id': video_id})
    item.update(id=video_id, watched_pct=watched, short=short, duration=100)
    return item


def test_render_items_hides_shorts_and_watched():
    xbmcaddon.SETTINGS.update(hide_shorts=True, hide_watched=True, watched_threshold=80)
    plugin = run('browse', '?id=FEtopics')
    shown = plugin._render_items([video('a'), video('b', watched=90), video('c', short=True), video('d', 50)],
                                 browse_id='FEtopics')
    assert [i['id'] for i in shown] == ['a', 'd']
    resume = [li for url, li, _ in xbmcplugin.ITEMS if url.endswith('v=d')][0]
    assert resume.tag.values['resumepoint'] == (50.0, 100)


def test_huge_view_counts_fit_a_c_int():
    """Music playlists hold videos with billions of views; 32-bit Kodi overflowed on setVotes."""
    item = video('a')
    item['views'] = 8_900_000_000
    run('browse', '?id=VLPLx')._render_items([item], browse_id='VLPLx')
    [(_, li, _)] = xbmcplugin.ITEMS
    assert li.tag.values['votes'] == 2 ** 31 - 1


def test_history_is_not_filtered_for_watched():
    xbmcaddon.SETTINGS.update(hide_watched=True, watched_threshold=80)
    shown = run('browse', '?id=FEhistory')._render_items([video('a', watched=100)], browse_id='FEhistory')
    assert [i['id'] for i in shown] == ['a']


def test_mix_lists_watch_next_panel_instead_of_browsing(monkeypatch):
    """browse VLRD... is rejected by YouTube, so a Mix is read from the next endpoint."""
    mix = 'RDAjc1PXQvWBY'
    in_mix = video('a')
    in_mix['target']['playlist_id'] = mix
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc)
        return {}

    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    monkeypatch.setattr(parser, 'parse_page', lambda resp: {'shelves': [
        {'items': [video('related')], 'continuation': 'RELATED'},
        {'items': [in_mix, video('b')], 'continuation': 'MORE'}]})
    run('browse', '?id=VL' + mix).dispatch()
    assert fetched == [{'ep': 'next', 'list': mix}]
    urls = [url for url, _, _ in xbmcplugin.ITEMS]
    assert urls[0].endswith('v=a') and len(urls) == 2
    assert 'ctoken=MORE' in urls[1] and 'id=VL' + mix in urls[1]
    # The next batch comes from the radio continuation.
    run('browse', '?id=VL%s&ctoken=MORE' % mix).dispatch()
    assert fetched[-1] == {'ep': 'next', 'ctoken': 'MORE'}


def test_failed_requests_show_friendly_messages(monkeypatch):
    import xbmcgui

    from resources.lib.youtube.innertube import InnerTubeError

    def fail(status):
        def browse(self):
            raise InnerTubeError('Request contains an invalid argument.', status)
        return browse

    for status, string_id in ((400, 30136), (403, 30135), (0, 30138), (503, 30137)):
        monkeypatch.setattr(router.Plugin, 'browse', fail(status))
        del xbmcgui.NOTIFICATIONS[:]
        run('browse', '?id=VLx').dispatch()
        assert 'str%d' % string_id in str(xbmcgui.NOTIFICATIONS)


def test_format_time():
    assert router.format_time(65) == '1:05'
    assert router.format_time(3725.5) == '1:02:05'


def test_chapters_seek_when_playing_and_start_there_otherwise(monkeypatch):
    import xbmc
    import xbmcgui

    found = [{'title': 'A', 'start': 0.0, 'thumb': ''}, {'title': 'B', 'start': 90.0, 'thumb': ''}]
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'chapters', lambda resp: found)
    picks = []

    def select(self, heading, items, preselect=-1, **kwargs):
        picks.append(preselect)
        return 1
    monkeypatch.setattr(xbmcgui.Dialog, 'select', select)

    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'http://127.0.0.1:1/mpd/abcdefghijk.mpd')
    monkeypatch.setattr(xbmc.Player, 'TIME', 120.0)
    monkeypatch.setattr(xbmc.Player, 'SEEKS', [])
    run('chapters', '?v=abcdefghijk').dispatch()
    assert picks == [1] and xbmc.Player.SEEKS == [90.0]

    # Playing as audio only is still playing: seek, don't start the video over.
    monkeypatch.setattr(xbmc.Player, 'AUDIO_ONLY', True)
    monkeypatch.setattr(xbmc.Player, 'SEEKS', [])
    monkeypatch.setattr(xbmc.Player, 'PLAYED', [])
    run('chapters', '?v=abcdefghijk').dispatch()
    assert picks[-1] == 1 and xbmc.Player.SEEKS == [90.0] and xbmc.Player.PLAYED == []
    monkeypatch.setattr(xbmc.Player, 'AUDIO_ONLY', False)

    monkeypatch.setattr(xbmc.Player, 'PLAYING', '')
    monkeypatch.setattr(xbmc.Player, 'PLAYED', [])
    run('chapters', '?v=abcdefghijk').dispatch()
    expected = router.url_for('play', v='abcdefghijk', t='90.000')
    assert expected in xbmc.Player.PLAYED


def test_flattened_search_keeps_next_page_and_rows_open_as_searches(monkeypatch):
    results = {'title': 'Search results for cats', 'items': [video('aaaaaaaaaaa')], 'continuation': 'MORE',
               'shorts': False, 'endpoint': None}
    recent = {'title': 'Recently uploaded', 'items': [video('bbbbbbbbbbb')], 'continuation': None,
              'shorts': False, 'endpoint': {'type': 'search', 'query': 'cats videos', 'params': 'eAE='}}
    page = {'header': None, 'tabs': [], 'shelves': [results, recent], 'continuation': None}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)

    xbmcaddon.SETTINGS['shelves_as_folders'] = False
    run('search', '?q=cats').dispatch()
    assert router.url_for('page', ep='search', ctoken='MORE', n=2) in [u for u, _, _ in xbmcplugin.ITEMS]

    xbmcplugin.reset()
    xbmcaddon.SETTINGS['shelves_as_folders'] = True
    run('search', '?q=cats').dispatch()
    assert router.url_for('search', q='cats videos', params='eAE=') in [u for u, _, _ in xbmcplugin.ITEMS]
    assert run('')._state()['search_history'] == ['cats']



def test_search_lists_results_with_side_rows_as_folders(monkeypatch):
    """With rows as folders (the default), the results still list directly; Shorts opens from a folder."""
    results = {'title': 'Search results for cats', 'items': [video('aaaaaaaaaaa')], 'continuation': 'MORE',
               'shorts': False, 'endpoint': None}
    shorts = {'title': 'Shorts', 'items': [video('sssssssssss', short=True)], 'continuation': None,
              'shorts': True, 'endpoint': None}
    page = {'header': None, 'tabs': [], 'shelves': [shorts, results], 'continuation': None}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)

    run('search', '?q=cats').dispatch()
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    assert urls[0].startswith(router.url_for('shelf')) and xbmcplugin.ITEMS[0][2]  # the Shorts folder
    assert xbmcplugin.ITEMS[0][1].properties.get('SpecialSort') == 'top'
    assert urls[1:] == [router.url_for('play', v='aaaaaaaaaaa'),
                        router.url_for('page', ep='search', ctoken='MORE', n=2)]

def feed_page():
    def shelf(title, ids, shorts=False):
        return {'title': title, 'items': [video(i, short=shorts) for i in ids], 'continuation': None,
                'shorts': shorts, 'endpoint': None}
    return {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        shelf('Most relevant', 'rq'), shelf('', 'ab'), shelf('Shorts', 's', shorts=True), shelf('', 'c')]}


@pytest.mark.parametrize('hide_shorts', [False, True])
def test_subscriptions_list_newest_uploads_with_side_rows_as_folders(monkeypatch, hide_shorts):
    """Most relevant and Shorts (unless hidden) open from folders at the top; the list is the newest uploads."""
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: desc)
    monkeypatch.setattr(parser, 'parse_page', lambda desc: feed_page())
    xbmcaddon.SETTINGS['hide_shorts'] = hide_shorts
    run('browse', '?id=FEsubscriptions').dispatch()
    src = json.dumps({'ep': 'browse', 'id': 'FEsubscriptions', 'params': None}, sort_keys=True)
    folders = [(li.label, url) for url, li, folder in xbmcplugin.ITEMS if folder]
    expected = [('Most relevant', router.url_for('shelf', src=src, i=0))]
    if not hide_shorts:
        expected.append(('Shorts', router.url_for('shelf', src=src, i=2)))
    assert folders == expected
    assert all(li.properties.get('SpecialSort') == 'top' for _, li, folder in xbmcplugin.ITEMS if folder)
    assert [u for u, _, folder in xbmcplugin.ITEMS if not folder] == [router.url_for('play', v=v) for v in 'abc']


def test_listing_loads_several_pages_and_numbers_next_page(monkeypatch):
    def shelf(ids, token):
        return {'title': '', 'items': [video(i) for i in ids], 'continuation': token, 'shorts': False,
                'endpoint': None}
    pages = {None: ['a', 'b'], 'T2': ['b', 'c'], 'T3': ['d'], 'T4': ['e']}
    tokens = {None: 'T2', 'T2': 'T3', 'T3': 'T4', 'T4': None}
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc.get('ctoken'))
        return desc.get('ctoken')
    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    monkeypatch.setattr(parser, 'parse_page', lambda token: {
        'header': None, 'tabs': [], 'continuation': None, 'shelves': [shelf(pages[token], tokens[token])]})

    xbmcaddon.SETTINGS['pages_per_listing'] = 3
    run('browse', '?id=FEsubscriptions').dispatch()
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    assert fetched == [None, 'T2', 'T3']
    assert urls[:-1] == [router.url_for('play', v=v) for v in 'abcd']  # the overlap ('b') shows once
    assert urls[-1] == router.url_for('page', ep='browse', ctoken='T4', bid='FEsubscriptions', n=2)
    assert xbmcplugin.ITEMS[-1][1].label == 'str30102 (2)'
    assert all(li.has_video_tag for _, li, _ in xbmcplugin.ITEMS)  # Kodi gives no overlay without one (#1767)

    xbmcplugin.reset()
    run('page', '?ep=browse&ctoken=T4&bid=FEsubscriptions&n=2').dispatch()
    assert [u for u, _, _ in xbmcplugin.ITEMS] == [router.url_for('play', v='e')]


def test_a_continuation_that_only_repeats_the_listing_ends_it(monkeypatch):
    """The account's Playlists page answers its continuation with the same playlists and another token: the
    listing ends there instead of offering Next page forever."""
    def shelf(token):
        return {'title': '', 'items': [video(i) for i in ('a', 'b')], 'continuation': token, 'shorts': False,
                'endpoint': None}
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc.get('ctoken'))
        return desc.get('ctoken')
    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    monkeypatch.setattr(parser, 'parse_page', lambda token: {
        'header': None, 'tabs': [], 'continuation': None, 'shelves': [shelf((token or 'T1') + '+')]})
    xbmcaddon.SETTINGS['pages_per_listing'] = 3
    run('browse', '?id=FEplaylist_aggregation').dispatch()
    assert fetched == [None, 'T1+']
    assert [u for u, _, _ in xbmcplugin.ITEMS] == [router.url_for('play', v=v) for v in 'ab']  # no Next page


def test_rows_listing_loads_three_pages_of_rows(monkeypatch):
    """Home shows rows as folders; one page holds only a few rows, so the next two come with it."""
    def shelf(title):
        return {'title': title, 'items': [video(title.lower())], 'continuation': None, 'shorts': False,
                'endpoint': None}
    pages = {None: ['Recommended', 'Music'], 'T2': ['Music', 'News'], 'T3': ['Gaming'], 'T4': ['Live']}
    tokens = {None: 'T2', 'T2': 'T3', 'T3': 'T4', 'T4': None}
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc.get('ctoken'))
        return desc.get('ctoken')
    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    monkeypatch.setattr(parser, 'parse_page', lambda token: {
        'header': None, 'tabs': [], 'continuation': tokens[token], 'shelves': [shelf(t) for t in pages[token]]})

    xbmcaddon.SETTINGS['pages_per_listing'] = 2
    run('browse', '?id=FEtopics').dispatch()
    assert fetched[:3] == [None, 'T2', 'T3']
    labels = [li.label for _, li, _ in xbmcplugin.ITEMS]
    assert labels == ['Recommended', 'Music', 'News', 'Gaming', 'str30102 (2)']  # 'Music' repeated once
    gaming = xbmcplugin.ITEMS[3][0]
    assert gaming == router.url_for('shelf', src=json.dumps({'ctoken': 'T3', 'ep': 'browse'}, sort_keys=True), i=0)
    assert xbmcplugin.ITEMS[-1][0] == router.url_for('page', ep='browse', ctoken='T4', bid='FEtopics', n=2)


def test_search_continuation_keeps_to_the_results_row(monkeypatch):
    """Each page of search results repeats side rows such as Songs; only the results continue."""
    def shelf(title, ids, token):
        return {'title': title, 'items': [video(i) for i in ids], 'continuation': token, 'shorts': False,
                'endpoint': None}
    pages = {'T2': [shelf('Results', ['a'], 'T3'), shelf('Songs', ['s'], None)],
             'T3': [shelf('Results', ['b'], 'T4'), shelf('Songs', ['s'], None)]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: desc['ctoken'])
    monkeypatch.setattr(parser, 'parse_page', lambda token: {
        'header': None, 'tabs': [], 'continuation': None, 'shelves': pages[token]})
    xbmcaddon.SETTINGS['pages_per_listing'] = 2
    run('page', '?ep=search&ctoken=T2&n=2').dispatch()
    assert [u for u, _, _ in xbmcplugin.ITEMS] == [router.url_for('play', v='a'), router.url_for('play', v='b'),
                                                    router.url_for('page', ep='search', ctoken='T4', n=3)]


def test_new_search_runs_as_a_script_not_a_folder():
    """As a folder, Kodi undid the Container.Update to the results by going back from the failed folder."""
    run('search').dispatch()
    new_search = [entry for entry in xbmcplugin.ITEMS if entry[0] == router.url_for('search/new')]
    assert new_search and new_search[0][2] is False


def test_shorts_menu_entry_runs_as_a_script(monkeypatch):
    """Shorts starts playback; as a folder its failed listing made Kodi leave the add-on."""
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run('').dispatch()
    folders = {url: folder for url, _, folder in xbmcplugin.ITEMS}
    assert folders[router.url_for('shorts', params='CA8=')] is False
    assert folders[router.url_for('accounts')] is False  # only opens a dialog
    assert folders[router.url_for('browse', id='FEtopics', title='Home')] is True
    assert folders[router.url_for('tv')] is False


def test_window_entries_are_folders_for_shortcut_pickers(monkeypatch):
    """Skin shortcut pickers (read from the home screen) only offer an add-on's folders."""
    monkeypatch.setitem(xbmc.CONDITIONS, 'Window.IsMedia', False)
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run('').dispatch()
    folders = {url: folder for url, _, folder in xbmcplugin.ITEMS}
    assert folders[router.url_for('tv')] is True
    assert folders[router.url_for('accounts')] is True


def test_window_entries_are_not_video_items(monkeypatch):
    """Kodi offers Mark as watched, Play and Queue on a non-folder item that has a video info tag (#1554)."""
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run('').dispatch()
    items = {url: li for url, li, _ in xbmcplugin.ITEMS}
    for url in (router.url_for('tv'), router.url_for('accounts')):
        assert not items[url].has_video_tag
        assert items[url].getProperty('IsPlayable') != 'true'


def test_accounts_entry_can_be_hidden(monkeypatch):
    xbmcaddon.SETTINGS['show_accounts'] = False
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run('').dispatch()
    urls = [url for url, _, _ in xbmcplugin.ITEMS]
    assert router.url_for('accounts') not in urls
    assert router.url_for('tv') in urls


def test_tv_interface_entry_can_be_hidden(monkeypatch):
    xbmcaddon.SETTINGS['show_tv_interface'] = False
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run('').dispatch()
    urls = [url for url, _, _ in xbmcplugin.ITEMS]
    assert router.url_for('tv') not in urls
    assert router.url_for('accounts') in urls


def test_tv_interface_from_a_shortcut_replaces_the_videos_window_with_home(monkeypatch):
    """A home menu shortcut opens the entry as a folder in the Videos window, which would otherwise stay
    behind the TV interface and show again when it closes."""
    import xbmc

    from resources.lib.youtube import tv

    order = []
    monkeypatch.setattr(xbmcplugin, 'endOfDirectory', lambda handle, succeeded=True, **kw: order.append(succeeded))
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: order.append(command))
    monkeypatch.setattr(tv, 'open_window', lambda: order.append('window'))
    run('tv').dispatch()
    assert order == [False, 'ReplaceWindow(Home)', 'window']


def test_tv_interface_run_from_the_menu_leaves_the_window_alone(monkeypatch):
    import xbmc

    from resources.lib.youtube import tv

    order = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: order.append(command))
    monkeypatch.setattr(tv, 'open_window', lambda: order.append('window'))
    router.Plugin([router.url_for('tv'), '-1', '']).dispatch()
    assert order == ['window']


def opened_windows(monkeypatch, route, setting, media_window=True):
    """Dispatch a route with the launch setting and say whether the TV interface opened."""
    import xbmc

    from resources.lib.youtube import tv

    opened = []
    xbmcaddon.SETTINGS['open_tv_on_launch'] = setting
    monkeypatch.setitem(xbmc.CONDITIONS, 'Window.IsMedia', media_window)
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: None)
    monkeypatch.setattr(tv, 'open_window', lambda: opened.append(True))
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    run(route).dispatch()
    return bool(opened)


def test_launching_the_addon_opens_the_tv_interface_when_set(monkeypatch):
    assert opened_windows(monkeypatch, '', True)
    assert not [item for item in xbmcplugin.ITEMS if item[0] != router.url_for('tv')]


def test_launching_the_addon_lists_the_menu_by_default(monkeypatch):
    assert not opened_windows(monkeypatch, '', False)
    assert xbmcplugin.ITEMS


def test_menu_read_from_outside_a_media_window_is_still_listed(monkeypatch):
    """A widget or a skin's shortcut picker needs the items, not a window."""
    assert not opened_windows(monkeypatch, '', True, media_window=False)
    assert xbmcplugin.ITEMS


def test_fallback_to_the_main_menu_does_not_open_the_tv_interface(monkeypatch):
    """After playback Kodi may ask for a route without its query; the menu is shown in its place."""
    assert not opened_windows(monkeypatch, 'browse/', True)
    assert xbmcplugin.ITEMS


def test_empty_page_shows_youtubes_own_message(monkeypatch):
    import xbmcgui

    promo = {'bodyText': {'runs': [{'text': 'Videos you upload to YouTube will appear here'}]}}
    resp = {'contents': {'tvBrowseRenderer': {'content': {'tvSurfaceContentRenderer': {'content': {
        'genericPromoRenderer': promo}}}}}}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: resp)
    run('browse', '?id=FEmy_videos').dispatch()
    assert 'Videos you upload to YouTube will appear here' in str(xbmcgui.NOTIFICATIONS)


def test_channel_rows_pointing_back_at_the_channel_open_the_row(monkeypatch):
    """The TV client ignores a channel's web tab params and returns the channel page again."""
    def shelf(title, endpoint):
        return {'title': title, 'items': [video(title[:11].ljust(11, 'x'))], 'continuation': 'C', 'shorts': False,
                'endpoint': endpoint}
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        shelf('Videos', {'type': 'browse', 'browse_id': 'UCchan', 'params': 'EgZ2aWRlb3M='}),
        shelf('A playlist', {'type': 'browse', 'browse_id': 'VLPLx', 'params': None})]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=UCchan').dispatch()
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    assert urls[0].startswith(router.url_for('shelf'))
    assert urls[1] == router.url_for('browse', id='VLPLx', title='A playlist')



def test_channel_lists_its_videos_with_other_rows_as_folders_on_top(monkeypatch):
    """A channel opens on its Videos row's videos; For You, Popular videos and Past live streams are folders above
    them, and the Videos row's continuation pages on."""
    def shelf(title, ids, endpoint=None, continuation=None):
        return {'title': title, 'items': [video(i) for i in ids], 'continuation': continuation, 'shorts': False,
                'endpoint': endpoint}
    tab = {'type': 'browse', 'browse_id': 'UCchan'}
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        shelf('For You', ['foryouxxxxx']),
        shelf('Popular videos', ['popularxxxx'], dict(tab, params='EgZ2aWRlb3MYASAAcAbyBg0KCzoEIgIIAqIBAggB')),
        shelf('Videos', ['newestxxxxx', 'olderxxxxxx'], dict(tab, params='EgZ2aWRlb3MYAyAAcALyBg0KCzoEIgIIBKIBAggB'),
              continuation='MORE'),
        shelf('Past live streams', ['livexxxxxxx'], dict(tab, params='EgZ2aWRlb3MYAyACOARwAPIGCQoHegCiAQIIAQ=='))]}
    xbmcaddon.SETTINGS['pages_per_listing'] = 1
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=UCchan').dispatch()
    folders = [li.label for _, li, folder in xbmcplugin.ITEMS if folder and li.getProperty('SpecialSort') == 'top']
    assert folders == ['For You', 'Popular videos', 'Past live streams']
    videos = [urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['v'][0]
              for url, _, folder in xbmcplugin.ITEMS if not folder and 'channel/search' not in url]
    assert videos == ['newestxxxxx', 'olderxxxxxx']
    next_url = xbmcplugin.ITEMS[-1][0]
    assert next_url.startswith(router.url_for('page')) and 'ctoken=MORE' in next_url


def _channel_page():
    """A channel page: its Videos row between For You and Past live streams."""
    def shelf(title, ids, params=None):
        endpoint = {'type': 'browse', 'browse_id': 'UCchan', 'params': params} if params else None
        return {'title': title, 'items': [video(i) for i in ids], 'continuation': None, 'shorts': False,
                'endpoint': endpoint}
    return {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        shelf('For You', ['foryouxxxxx']),
        shelf('Videos', ['newestxxxxx', 'olderxxxxxx'], 'EgZ2aWRlb3MYAyAAcALyBg0KCzoEIgIIBKIBAggB'),
        shelf('Past live streams', ['livexxxxxxx'], 'EgZ2aWRlb3MYAyACOARwAPIGCQoHegCiAQIIAQ==')]}


def _open_channel(monkeypatch, query='?id=UCchan&title=Chan', mode=None):
    if mode is not None:
        xbmcaddon.SETTINGS['channel_rows'] = mode
    page = _channel_page()
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', query).dispatch()
    return [(li.label, folder) for url, li, folder in xbmcplugin.ITEMS if 'channel/search' not in url]


def test_a_channel_offers_search_this_channel_on_top(monkeypatch):
    _open_channel(monkeypatch)
    url, li, folder = xbmcplugin.ITEMS[0]
    assert li.label == '[B]str30343[/B]' and li.getProperty('SpecialSort') == 'top' and not folder
    assert url == router.url_for('channel/search/new', id='UCchan', title='Chan')


def test_search_this_channel_has_an_overlay_like_its_other_rows_but_is_no_video(monkeypatch):
    """Kodi gives no overlay without a video info tag (#1766), but takes a non-folder item with one for a video
    (#1554): Play and Queue need a title, Mark as watched a play count of 0, as -1 (not set) reads too."""
    _open_channel(monkeypatch)
    li = xbmcplugin.ITEMS[0][1]
    assert all(li.has_video_tag for _, li, _ in xbmcplugin.ITEMS)
    assert li.tag.getTitle() == '' and li.tag.getPlaycount() < -1


def test_search_this_channel_can_move_to_the_videos_menus(monkeypatch):
    """With hide_channel_search, a channel's page starts with its videos, and their menus offer the search."""
    xbmcaddon.SETTINGS[router.HIDE_CHANNEL_SEARCH] = True
    page = _channel_page()
    for shelf in page['shelves']:
        for item in shelf['items']:
            item.update(channel_id='UCchan', channel='Chan')
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=UCchan&title=Chan').dispatch()
    assert not [url for url, _, _ in xbmcplugin.ITEMS if 'channel/search' in url]
    videos = [li for url, li, _ in xbmcplugin.ITEMS if '/play/' in url]
    entry = ('str30343', 'RunPlugin(%s)' % router.url_for('channel/search/new', id='UCchan', title='Chan'))
    assert videos and all(entry in li.context_menu for li in videos)


def test_videos_menus_have_no_channel_search_while_the_page_shows_it(monkeypatch):
    _open_channel(monkeypatch)
    assert not [li for url, li, _ in xbmcplugin.ITEMS
                if '/play/' in url and any('channel/search' in action for _, action in li.context_menu)]


def test_search_this_channel_from_a_menu_asks_and_opens_the_results(monkeypatch):
    calls = []
    monkeypatch.setattr(xbmcgui.Dialog, 'input', lambda self, heading, *a, **k: 'mars')
    monkeypatch.setattr(xbmc, 'executebuiltin', calls.append)
    router.Plugin(['plugin://plugin.video.youtube/channel/search/new', '-1', '?id=UCchan&title=Chan']).dispatch()
    assert calls == ['Container.Update(%s)' % router.url_for('channel/search', id='UCchan', q='mars', title='Chan')]


def test_search_this_channel_asks_and_opens_the_results(monkeypatch):
    calls = []
    monkeypatch.setattr(xbmcgui.Dialog, 'input', lambda self, heading, *a, **k: 'phone')
    monkeypatch.setattr(xbmc, 'executebuiltin', calls.append)
    run('channel/search/new', '?id=UCchan&title=Chan').dispatch()
    assert calls == ['Container.Update(%s)' % router.url_for('channel/search', id='UCchan', q='phone', title='Chan')]


def test_channel_search_lists_the_results_and_pages_on(monkeypatch):
    fetched = []
    page = {'items': [video('aaaaaaaaaaa'), video('bbbbbbbbbbb')], 'continuation': 'MORE', 'message': ''}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or {})
    monkeypatch.setattr(parser, 'parse_channel_search', lambda resp: page)
    run('channel/search', '?id=UCchan&q=phone').dispatch()
    assert fetched == [{'ep': 'channel_search', 'id': 'UCchan', 'q': 'phone', 'ctoken': None}]
    urls = [url for url, _, _ in xbmcplugin.ITEMS]
    assert ['v=' + v in u for u, v in zip(urls, ('aaaaaaaaaaa', 'bbbbbbbbbbb'))] == [True, True]
    assert urls[-1] == router.url_for('channel/search', id='UCchan', q='phone', ctoken='MORE', n=2)


def test_channel_search_says_when_nothing_matched(monkeypatch):
    shown = []
    page = {'items': [], 'continuation': None, 'message': 'This channel has no content that matched "x".'}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_channel_search', lambda resp: page)
    monkeypatch.setattr(router, '_notify', lambda message, error=False: shown.append(message))
    run('channel/search', '?id=UCchan&q=x').dispatch()
    assert shown == [page['message']] and not xbmcplugin.ITEMS


def test_a_channels_other_rows_can_be_hidden(monkeypatch):
    """With channel_rows set to hide, a channel opens on its videos, newest first."""
    assert _open_channel(monkeypatch, mode=router.CHANNEL_ROWS_HIDE) == [
        ('newestxxxxx', False), ('olderxxxxxx', False)]


def test_a_channels_other_rows_can_go_in_one_folder(monkeypatch):
    """With channel_rows set to group, one More from this channel folder takes the rows' place above the videos,
    and opens a listing of just those rows."""
    listed = _open_channel(monkeypatch, mode=router.CHANNEL_ROWS_GROUP)
    assert listed == [('str30327 (2)', True), ('newestxxxxx', False), ('olderxxxxxx', False)]
    assert not [url for url, _, _ in xbmcplugin.ITEMS if 'channel/search' in url]  # it went in the folder
    more_url = xbmcplugin.ITEMS[0][0]
    assert more_url == router.url_for('browse', id='UCchan', rows=1, title='Chan')
    xbmcplugin.reset()
    assert _open_channel(monkeypatch, '?' + more_url.split('?', 1)[1]) == [
        ('For You', True), ('Past live streams', True)]


CHANNEL_HEADER = {'kind': 'channel', 'title': 'Chan', 'plot_lines': ['@chan'], 'thumb': '', 'fanart': ''}


def _open_channel_with_header(monkeypatch, query='?id=UCchan&title=Chan', mode=None):
    """A channel's page with its name entry: every item listed, as (label, url)."""
    if mode is not None:
        xbmcaddon.SETTINGS['channel_rows'] = mode
    page = dict(_channel_page(), header=CHANNEL_HEADER)
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    xbmcplugin.reset()
    run('browse', query).dispatch()
    return [(li.label, url) for url, li, _ in xbmcplugin.ITEMS]


def kinds(listed):
    """Each listed item as name (the channel's name entry), search, more (the folder), a row's title or a video."""
    def kind(label, url):
        if label == '[B]Chan[/B]':
            return 'name'
        if 'channel/search' in url:
            return 'search'
        if 'rows=1' in url:
            return 'more'
        return label if '/play/' not in url else 'video'
    return [kind(label, url) for label, url in listed]


def test_a_channels_name_and_search_follow_its_other_rows(monkeypatch):
    """#1671: shown, they're above the rows; grouped, in the More from this channel folder, first; hidden, left
    out, and Search this channel is in the videos' menus."""
    assert kinds(_open_channel_with_header(monkeypatch)) == [
        'name', 'search', 'For You', 'Past live streams', 'video', 'video']
    grouped = _open_channel_with_header(monkeypatch, mode=router.CHANNEL_ROWS_GROUP)
    assert kinds(grouped) == ['more', 'video', 'video']
    folder = '?' + grouped[0][1].split('?', 1)[1]
    assert kinds(_open_channel_with_header(monkeypatch, folder)) == ['name', 'search', 'For You', 'Past live streams']
    assert kinds(_open_channel_with_header(monkeypatch, mode=router.CHANNEL_ROWS_HIDE)) == ['video', 'video']
    assert router.channel_search_in_menus()


def test_hide_channel_search_still_moves_search_to_the_menus_when_grouped(monkeypatch):
    xbmcaddon.SETTINGS[router.HIDE_CHANNEL_SEARCH] = True
    grouped = _open_channel_with_header(monkeypatch, mode=router.CHANNEL_ROWS_GROUP)
    folder = '?' + grouped[0][1].split('?', 1)[1]
    assert kinds(_open_channel_with_header(monkeypatch, folder)) == ['name', 'For You', 'Past live streams']
    assert router.channel_search_in_menus()


def test_search_stays_off_the_menus_while_a_channel_page_shows_it():
    xbmcaddon.SETTINGS['channel_rows'] = router.CHANNEL_ROWS_GROUP
    assert not router.channel_search_in_menus()


def test_other_pages_keep_their_name_entry_whatever_channel_rows_says(monkeypatch):
    xbmcaddon.SETTINGS['channel_rows'] = router.CHANNEL_ROWS_HIDE
    header = dict(CHANNEL_HEADER, kind='playlist', title='A playlist')
    page = {'header': header, 'tabs': [], 'continuation': None,
            'shelves': [{'title': '', 'items': [video('aaaaaaaaaaa')], 'continuation': None, 'shorts': False,
                         'endpoint': None}]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=VLPLx').dispatch()
    assert xbmcplugin.ITEMS[0][1].label == '[B]A playlist[/B]'


def test_a_channels_other_rows_show_above_its_videos_by_default(monkeypatch):
    assert _open_channel(monkeypatch) == [('For You', True), ('Past live streams', True),
                                          ('newestxxxxx', False), ('olderxxxxxx', False)]


def test_rows_with_a_page_of_their_own_can_be_pinned(monkeypatch):
    """Library's Liked videos and Watch later rows open their own page, so they can go in the main menu;
    a row that only lists its own items can't."""
    def shelf(title, endpoint):
        return {'title': title, 'items': [video(title[:11].ljust(11, 'x'))], 'continuation': None,
                'shorts': False, 'endpoint': endpoint}
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        shelf('Liked videos', {'type': 'browse', 'browse_id': 'VLLL', 'params': None}),
        shelf('Featured', None)]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=FElibrary').dispatch()
    liked, featured = (li for _, li, _ in xbmcplugin.ITEMS)
    pin = router.url_for('pin', id='VLLL', title='Liked videos')
    assert liked.context_menu == [('str30106', 'RunPlugin(%s)' % pin), router._refresh_entry()]
    assert featured.context_menu == [router._refresh_entry()]


def test_subscribed_channels_folder_can_be_pinned(monkeypatch):
    """Subscriptions' Channels folder goes in the main menu as an entry of its own, opening the channel list."""
    tabs = [{'title': 'All', 'selected': True}] + [
        {'title': name, 'selected': False, 'channel_id': 'UC' + name} for name in ('a', 'b', 'c')]
    page = {'header': None, 'tabs': tabs, 'continuation': None, 'shelves': []}
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=FEsubscriptions').dispatch()
    _, folder, _ = xbmcplugin.ITEMS[0]
    pin_action = next(action for _, action in folder.context_menu if 'pin/?' in action)
    path, query = pin_action[len('RunPlugin('):-1].split('?', 1)
    run(path.rstrip('/').rsplit('/', 1)[1], '?' + query).dispatch()
    entries, _ = run('').menu_entries()
    pinned = next(e for e in entries if e['id'] == 'subscribed_channels')
    assert pinned['target'] == {'type': 'browse', 'browse_id': 'FEsubscriptions', 'params': None, 'tabs': 1}
    xbmcplugin.ITEMS[:] = []
    run('')._add_menu_entry(pinned)
    url, _, folder = xbmcplugin.ITEMS[-1]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert folder and query['id'] == ['FEsubscriptions'] and query['tabs'] == ['1']


def test_subscribed_channels_open_the_channel_page(monkeypatch):
    """A channel in Subscriptions' channel list opens its own page, with its other rows, as Go to channel does;
    not the Subscriptions feed narrowed to it."""
    tab = dict(parser.channel_item('FEsubscriptions', 'Some channel'), kind='tab', channel_id='UCsome')
    tab['target']['params'] = 'igMaChhVQ3NvbWU='
    other = dict(parser.channel_item('FEsubscriptions', 'No channel'), kind='tab')
    page = {'header': None, 'tabs': [{'title': 'All', 'selected': True}, tab, other], 'continuation': None,
            'shelves': []}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=FEsubscriptions&tabs=1').dispatch()
    queries = [urllib.parse.parse_qs(urllib.parse.urlsplit(url).query) for url, _, _ in xbmcplugin.ITEMS]
    assert queries[0]['id'] == ['UCsome'] and 'params' not in queries[0]
    assert queries[1]['id'] == ['FEsubscriptions']  # no channel id known: left as it was


def test_channel_page_tab_leaves_other_tabs_alone():
    tab = {'title': 'Music', 'target': {'type': 'browse', 'browse_id': 'FEmusic'}, 'channel_id': ''}
    assert router.channel_page_tab(tab) is tab


def _pin_from(item, monkeypatch):
    """Run an item's Add to main menu, as Kodi would."""
    pin_action = next(action for _, action in item.context_menu if 'pin/?' in action)
    path, query = pin_action[len('RunPlugin('):-1].split('?', 1)
    run(path.rstrip('/').rsplit('/', 1)[1], '?' + query).dispatch()


def test_pinned_entries_the_add_on_named_follow_its_language(monkeypatch):
    """Subscriptions' Channels folder and a row YouTube gave no title are named by the add-on: pinned, they're
    named in the add-on's language of the moment, not the one they were pinned in."""
    tabs = [{'title': 'All', 'selected': True}] + [
        {'title': name, 'selected': False, 'channel_id': 'UC' + name} for name in ('a', 'b', 'c')]
    untitled = {'title': '', 'items': [video('abcdefghijk')], 'continuation': None, 'shorts': False,
                'endpoint': {'type': 'browse', 'browse_id': 'VLPLx', 'params': None}}
    others = [dict(untitled, title=title, items=[video(title * 11)], endpoint=None) for title in 'bc']
    pages = {'FEsubscriptions': {'header': None, 'tabs': tabs, 'continuation': None, 'shelves': []},
             'FElibrary': {'header': None, 'tabs': [], 'continuation': None, 'shelves': [untitled] + others}}
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: desc['id'])
    monkeypatch.setattr(parser, 'parse_page', lambda browse_id: pages[browse_id])
    for browse_id in pages:
        xbmcplugin.ITEMS[:] = []
        run('browse', '?id=' + browse_id).dispatch()
        _pin_from(xbmcplugin.ITEMS[0][1], monkeypatch)
    monkeypatch.setitem(xbmcaddon.STRINGS, 30134, 'Kanäle')
    monkeypatch.setitem(xbmcaddon.STRINGS, 30133, 'Empfohlen')
    titles = {e['id']: e['title'] for e in run('').menu_entries()[0]}
    assert titles['subscribed_channels'] == 'Kanäle' and titles['VLPLx'] == 'Empfohlen'


def test_channels_pinned_before_keep_up_with_the_language_and_other_pins_keep_their_title(monkeypatch):
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: guide_entries())
    monkeypatch.setitem(xbmcaddon.STRINGS, 30134, 'Kanäle')
    plugin = run('')
    plugin._save_state({'menu': {'pinned': [
        {'id': 'subscribed_channels', 'title': 'Channels', 'thumb': '', 'browse_id': 'FEsubscriptions', 'tabs': 1},
        {'id': 'VLLL', 'title': 'Liked videos', 'thumb': ''}]}})
    titles = {e['id']: e['title'] for e in plugin.menu_entries()[0]}
    assert titles['subscribed_channels'] == 'Kanäle' and titles['VLLL'] == 'Liked videos'


def playlist_items(monkeypatch, ids):
    items = []
    for video_id in ids:
        item = parser._item_base('video', 'T ' + video_id, '', {'type': 'video', 'video_id': video_id})
        item['id'] = video_id
        items.append(item)
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: {'shelves': [{'items': items}]})


def queued(query):
    del xbmc.Player.PLAYED[:], xbmc.Player.START_POSITIONS[:]
    router.Plugin(['plugin://plugin.video.youtube/play_playlist', '1', query]).dispatch()
    playlist = xbmc.Player.PLAYED[-1]
    return [url.rsplit('=', 1)[1] for url, _ in playlist.items], xbmc.Player.START_POSITIONS[-1]


def test_playlist_order_and_start_video(monkeypatch):
    playlist_items(monkeypatch, ['a', 'b', 'c'])
    assert queued('?list=PLx') == (['a', 'b', 'c'], 0)
    assert queued('?list=PLx&order=reverse') == (['c', 'b', 'a'], 0)
    assert queued('?list=PLx&v=b') == (['a', 'b', 'c'], 1)
    # A chosen first video keeps the playlist's order, even when shuffle is asked for.
    assert queued('?list=PLx&order=shuffle&v=c') == (['a', 'b', 'c'], 2)
    shuffled, position = queued('?list=PLx&order=shuffle')
    assert sorted(shuffled) == ['a', 'b', 'c'] and position == 0


def test_play_random_plays_one_of_the_playlists_videos_alone(monkeypatch):
    playlist_items(monkeypatch, ['a', 'b', 'c'])
    picked, position = queued('?list=PLx&order=random')
    assert len(picked) == 1 and picked[0] in ('a', 'b', 'c') and position == 0
    # A chosen first video keeps the playlist's order.
    assert queued('?list=PLx&order=random&v=b') == (['a', 'b', 'c'], 1)


@pytest.mark.parametrize('shuffle, random_one, expected', [
    (False, False, ['str30126']),
    (True, False, ['str30126', 'str30414']),
    (False, True, ['str30126', 'str30415']),
    (True, True, ['str30126', 'str30414', 'str30415']),
])
def test_playlists_menus_offer_shuffle_and_play_random_as_their_settings_say(monkeypatch, shuffle, random_one,
                                                                            expected):
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_SHUFFLE, shuffle)
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_PLAY_RANDOM, random_one)
    menu = router._folder_menu({'kind': 'playlist', 'title': 'P', 'thumb': '', 'channel_id': '',
                                'target': {'type': 'browse', 'browse_id': 'VLPLx'}})
    assert [label for label, _ in menu] == expected
    orders = {'str30414': 'shuffle', 'str30415': 'random'}
    for label, action in menu[1:]:
        assert action == 'RunPlugin(%s)' % router.url_for('play_playlist', list='PLx', order=orders[label])


def test_header_info_play_button_plays_the_whole_playlist(monkeypatch):
    """The info dialog's Play on a playlist page's header failed with "One or more items failed to play"."""
    assert router.header_playlist('VLPLx') == 'PLx'
    assert router.header_playlist('UCabc') == 'UUabc'  # a channel's uploads
    assert router.header_playlist('FEtopics') is None
    shown = []
    monkeypatch.setattr(xbmcgui.Dialog, 'info', lambda self, li: shown.append(li))
    header = json.dumps({'title': 'A playlist', 'plot': '', 'thumb': None, 'fanart': None})
    run('details', '?' + urllib.parse.urlencode({'header': header, 'list': 'PLx'})).dispatch()
    assert shown[0].path == router.url_for('play_playlist', list='PLx')
    # Kodi starts it as a playable item: fail that resolve before the playlist plays, or Kodi skips video one.
    playlist_items(monkeypatch, ['a', 'b'])
    assert queued('?list=PLx') == (['a', 'b'], 0)
    assert xbmcplugin.RESOLVED[0][0] is False


class PlayerApi:
    """Just enough InnerTube for play(): one player response, signed out."""
    hl = 'en'

    def __init__(self, resp=None, error=None):
        self.resp, self.error = resp, error

    def player(self, video_id):
        if self.error:
            raise self.error
        return self.resp, {'ua': 'Test UA/1.0'}

    def signed_in(self):
        return False


def play(api, monkeypatch, port='50152', reads=None, query=''):
    """Play through the router. `reads` stands in for http.request, which reads the start of a format's
    index for the frame rate; by default nothing answers, as offline. `query` adds to the play URL's."""
    from resources.lib.youtube import http

    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', reads or offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', port)
    plugin = run('play', '?v=abcdefghijk' + query)
    plugin.api = api
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    return ok, li


def test_play_serves_a_dash_manifest(monkeypatch):
    from test_mpd import FORMATS
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and li.path == 'http://127.0.0.1:50152/mpd/abcdefghijk.mpd'
    assert li.label == 'T' and li.tag.getTitle() == 'T'  # not "play" when played by its URL
    assert li.mime == 'application/dash+xml'
    assert li.properties['inputstream.adaptive.stream_headers'] == 'User-Agent=Test%20UA/1.0'
    assert 'inputstream.adaptive.play_timeshift_buffer' not in li.properties


KORE = 'plugin://plugin.video.youtube/play/?video_id=abcdefghijk'  # a path of earlier versions, as Kore sends


def handed_over_play(monkeypatch, query='?video_id=abcdefghijk', resume='resume:false', focused='', live=False,
                     pending=''):
    """Play as a remote's Player.Open does (Kore sends a path of earlier versions); returns the resolved item and
    what the service was asked to start it at. `focused`: the path of the item Kodi's lists have the focus on;
    `pending`: what the service was asked before and didn't get to."""
    from test_mpd import FORMATS
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    if live:
        resp = {'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'},
                'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    monkeypatch.setitem(xbmcgui._PROPERTIES, playback.PROPERTY, pending)  # and put back once the test is over
    monkeypatch.setitem(xbmc.INFO_LABELS, 'ListItem.FileNameAndPath', focused)
    plugin = router.Plugin(['plugin://plugin.video.youtube/play/', '1', query, resume])
    plugin.api = PlayerApi(resp)
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    wanted = xbmcgui.Window(10000).getProperty(playback.PROPERTY)
    return ok, li, json.loads(wanted) if wanted else None


def test_handed_over_video_resumes(monkeypatch):
    """Kodi keeps a resume point for the path Kore sent, but plays it from the start: the service resumes it."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', True)
    ok, li, wanted = handed_over_play(monkeypatch)
    assert ok and wanted['resume'] == KORE and 'StartOffset' not in li.properties
    assert 0 < wanted['until'] - playback.time.time() <= playback.RESUME_WAIT


@pytest.mark.parametrize('setting, kwargs', [
    (True, {'resume': 'resume:true'}),  # Kodi resumes it already
    (True, {'focused': KORE}),  # picked in a list, where Kodi offers to resume: played from the beginning by choice
    (True, {'live': True}),
    (False, {}),
])
def test_handed_over_video_starts_where_kodi_starts_it(monkeypatch, setting, kwargs):
    """Also when a play of that path which never started left its request behind."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', setting)
    for pending in ('', json.dumps({'resume': KORE, 'until': playback.time.time() + playback.RESUME_WAIT})):
        xbmcplugin.reset()
        ok, _li, wanted = handed_over_play(monkeypatch, pending=pending, **kwargs)
        assert ok and wanted is None


def test_own_path_is_not_resumed_but_for_the_playlist_handed_over_with_it(monkeypatch):
    """The add-on's own path, from its lists: Kodi offers to resume it itself. Starting a playlist handed over
    with this video, it plays from that path too: what the playlist asked for it stays, unless it is live."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', True)
    own = router.url_for('play', v='abcdefghijk')
    ok, _li, wanted = handed_over_play(monkeypatch, query='?v=abcdefghijk')
    assert ok and wanted is None
    pending = json.dumps({'resume': own, 'until': playback.time.time() + playback.RESUME_WAIT})
    xbmcplugin.reset()
    _ok, _li, wanted = handed_over_play(monkeypatch, query='?v=abcdefghijk', pending=pending)
    assert wanted == json.loads(pending)
    xbmcplugin.reset()
    _ok, _li, wanted = handed_over_play(monkeypatch, query='?v=abcdefghijk', pending=pending, live=True)
    assert wanted is None


def test_handed_over_start_time_wins_over_resuming(monkeypatch):
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', True)
    _ok, li, wanted = handed_over_play(monkeypatch, query='?video_id=abcdefghijk&seek=60')
    assert wanted == {'v': 'abcdefghijk', 't': 60.0} and li.properties['StartOffset'] == '60'


def handed_over_playlist(monkeypatch, query, resume='resume:false'):
    """Play a playlist of a, b and c as a remote's Player.Open does; returns the path the service was asked to
    resume, if any."""
    playlist_items(monkeypatch, ['a', 'b', 'c'])
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', True)
    monkeypatch.setitem(xbmcgui._PROPERTIES, playback.PROPERTY, '')
    monkeypatch.setattr(xbmc.Player, 'PLAYED', [])
    monkeypatch.setattr(xbmc.Player, 'START_POSITIONS', [])
    router.Plugin(['plugin://plugin.video.youtube/play/', '1', query, resume]).dispatch()
    wanted = xbmcgui.Window(10000).getProperty(playback.PROPERTY)
    return json.loads(wanted)['resume'] if wanted else None


def test_the_video_handed_over_with_its_playlist_resumes(monkeypatch):
    """Kore sends a video's link with its playlist as both. The video plays from the playlist, by the add-on's own
    path: the service resumes that one."""
    wanted = handed_over_playlist(monkeypatch, '?video_id=b&playlist_id=PLx&order=default')
    assert wanted == router.url_for('play', v='b')
    assert xbmc.Player.START_POSITIONS == [1]


@pytest.mark.parametrize('query, resume', [
    ('?playlist_id=PLx&order=default', 'resume:false'),  # the playlist alone: from its first video's start
    ('?video_id=z&playlist_id=PLx&order=default', 'resume:false'),  # not in it: likewise
    ('?video_id=b&playlist_id=PLx&order=default', 'resume:true'),
])
def test_a_handed_over_playlist_starts_from_the_beginning(monkeypatch, query, resume):
    assert handed_over_playlist(monkeypatch, query, resume) is None


def test_the_add_ons_own_playlist_path_is_not_resumed(monkeypatch):
    playlist_items(monkeypatch, ['a', 'b', 'c'])
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'resume_handed_over', True)
    monkeypatch.setitem(xbmcgui._PROPERTIES, playback.PROPERTY, '')
    assert queued('?list=PLx&v=b') == (['a', 'b', 'c'], 1)
    assert xbmcgui.Window(10000).getProperty(playback.PROPERTY) == ''


class UntitledApi(PlayerApi):
    """The signed-in TV player's way: a response with no title, author or description."""
    def __init__(self, resp, next_resp=None, error=None):
        super().__init__(resp)
        self.next_resp, self.next_error, self.nexts = next_resp, error, []

    def next(self, video_id=None, **kwargs):
        self.nexts.append(video_id)
        if self.next_error:
            raise self.next_error
        return self.next_resp


def untitled():
    from test_mpd import FORMATS
    return {'streamingData': {'adaptiveFormats': FORMATS},
            'videoDetails': {'videoId': 'abcdefghijk', 'channelId': 'UCx', 'lengthSeconds': '60'}}


def tv_play(api, monkeypatch):
    """Play as the TV player fallback does: the app clients refuse, the TV player answers."""
    from resources.lib.youtube.innertube import InnerTubeError
    plugin_tv = (api.resp, 'https://www.youtube.com/s/player/x/tv-player-ias.vflset/base.js')
    monkeypatch.setattr(router.Plugin, '_tv_fallback', lambda self, video_id: plugin_tv)
    monkeypatch.setattr(router.Plugin, '_sabr_item', lambda self, *a, **k: xbmcgui.ListItem(path='https://g/v?sabr=1'))
    api.error, api.resp = InnerTubeError('refused'), None
    return play(api, monkeypatch)


def test_play_names_a_video_the_tv_player_leaves_untitled(monkeypatch):
    meta = {'videoMetadataRenderer': {'title': {'runs': [{'text': 'From next'}]},
                                      'owner': {'videoOwnerRenderer': {'title': {'runs': [{'text': 'Channel'}]}}}}}
    api = UntitledApi(untitled(), {'contents': [meta]})
    ok, li = tv_play(api, monkeypatch)
    assert ok and api.nexts == ['abcdefghijk']
    assert li.label == 'From next' and li.tag.getTitle() == 'From next'


def test_play_asks_next_only_for_the_tv_players_untitled_video(monkeypatch):
    api = UntitledApi(untitled())
    play(api, monkeypatch)  # another client's untitled response: as before
    assert api.nexts == []


def test_play_still_plays_when_next_fails(monkeypatch):
    from resources.lib.youtube import http
    api = UntitledApi(untitled())
    api.next_error = http.HTTPError(500, b'', 'u')
    ok, _li = tv_play(api, monkeypatch)
    assert ok


def test_play_offers_single_streams_for_external_players(monkeypatch):
    """#1670: with the single stream settings, the served manifest holds one video (within Maximum quality) and
    one audio stream; MPV reads every stream offered before it starts."""
    from test_mpd import FORMATS, base_urls, itag

    from resources.lib.youtube import kodi
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'max_quality', 1080)
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'codec', 'vp9')
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.SINGLE_VIDEO, True)
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.SINGLE_AUDIO, True)
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, _ = play(PlayerApi(resp), monkeypatch)
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        streams = [itag(url) for url in base_urls(handle.read()) if 'itag=' in url]
    assert ok and len(streams) == 2 and streams[0] == '248'  # VP9 at 1080p, and the one allowed audio stream
    assert streams[1] in ('140', '251')


def test_play_and_choose_quality_respect_video_codecs(monkeypatch):
    """Unticked video codecs are left out of the served manifest and the Choose quality list."""
    from test_mpd import FORMATS, base_urls, itag

    from resources.lib.youtube import kodi
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'video_codecs', 'avc1,vp9')
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, _ = play(PlayerApi(resp), monkeypatch)
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        streams = [itag(url) for url in base_urls(handle.read()) if 'itag=' in url]
    assert ok and '399' not in streams and '248' in streams and '137' in streams

    offered = []
    monkeypatch.setattr(router, '_select_quality', lambda labels: offered.extend(labels) or 0)
    xbmcplugin.RESOLVED.clear()
    ok, _ = play(PlayerApi(resp), monkeypatch, query='?v=abcdefghijk&choose=1')
    assert ok and offered and all('AV1' not in label for label in offered)


def test_one_subtitle_prefers_kodis_language():
    subs = [{'lang': 'fr'}, {'lang': 'en-US'}, {'lang': 'en'}]
    assert router.one_subtitle(subs, 'en') == [{'lang': 'en-US'}]
    assert router.one_subtitle(subs, 'de') == [{'lang': 'fr'}]
    assert router.one_subtitle([], 'en') == []


def test_maximum_quality_cuts_the_manifest_only_where_isa_cant_or_with_one_video_stream():
    assert router.manifest_height(1080, single_video=False) == 0  # ISA keeps within it
    assert router.manifest_height(360, single_video=False) == 360
    assert router.manifest_height(1080, single_video=True) == 1080
    assert router.manifest_height(0, single_video=True) == 0


def frame_rate_play(monkeypatch, reads):
    """Play a 24 fps video with `reads` answering the index reads; the served frame rates and the reads."""
    from test_mpd import FORMATS, fmt

    from resources.lib.youtube import kodi
    videos = []
    for itag, bitrate, host in ((137, 4000000, 1), (136, 2000000, 1), (135, 1000000, 2)):
        video = fmt(itag, 'video/mp4; codecs="avc1.640028"', 1080, fps=24, bitrate=bitrate)
        video['url'] = 'https://rr%d---sn-x.googlevideo.com/videoplayback?itag=%d' % (host, itag)
        videos.append(video)
    resp = {'streamingData': {'adaptiveFormats': videos + FORMATS[-1:]},
            'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    asked = []

    def recording(url, headers=None, **kwargs):
        asked.append((urllib.parse.urlsplit(url).hostname, headers.get('Range'), kwargs.get('timeout'),
                      kwargs.get('priority')))
        return reads(url)
    ok, _ = play(PlayerApi(resp), monkeypatch, reads=recording)
    assert ok
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        rates = set(re.findall(r'frameRate="([^"]+)"', handle.read()))
    return rates, asked


def test_play_hints_the_frame_rate_the_index_gives(monkeypatch):
    from test_mpd import index_fixture
    rates, asked = frame_rate_play(monkeypatch, lambda url: (206, index_fixture('sidx-23.976fps.bin')))
    assert rates == {'24000/1001'}
    # one read, of the smallest format's index start, short, and never queued behind a hold
    from resources.lib.youtube import http
    assert asked == [('rr2---sn-x.googlevideo.com', 'bytes=101-200', router.RATE_TIMEOUT, http.BACKGROUND)]


@pytest.mark.parametrize('status', [403, 0])
def test_play_keeps_whole_rates_after_one_failed_read(monkeypatch, status):
    from resources.lib.youtube import http

    def failing(url):
        raise http.HTTPError(status, b'', url)
    rates, asked = frame_rate_play(monkeypatch, failing)
    assert rates == {'24'} and len(asked) == 1


def test_play_with_an_undecided_index_keeps_whole_rates_without_another_read(monkeypatch):
    from test_mpd import sidx
    rates, asked = frame_rate_play(monkeypatch, lambda url: (206, sidx(60000, [1500])))
    assert rates == {'24'} and len(asked) == 1


@pytest.mark.parametrize('max_quality, cap, manifest_cap', [
    (0, '', 0), (4320, '', 0), (2160, '4K', 0), (1440, '1440p', 0), (1080, '1080p', 0),
    (720, '720p', 0), (480, '480p', 0), (360, '', 360), (144, '', 144),
])
def test_maximum_quality_goes_to_isa_where_it_can_cap(max_quality, cap, manifest_cap):
    assert router.isa_resolution_cap(max_quality) == cap
    assert router.manifest_height_cap(max_quality) == manifest_cap


def test_play_keeps_every_quality_and_caps_through_isa(monkeypatch):
    """ISA's Manual OSD and Ask quality modes choose from the manifest, so Maximum quality doesn't trim it."""
    from test_mpd import FORMATS

    from resources.lib.youtube import kodi
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'max_quality', 1080)
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and li.properties['inputstream.adaptive.chooser_resolution_max'] == '1080p'
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        assert 'height="2160"' in handle.read()


class SignedInPlayerApi(PlayerApi):
    def signed_in(self):
        return True


def published(monkeypatch, query):
    """What a signed-in play with `query` tells the history service: {'report', 'watch_later'}."""
    from test_mpd import FORMATS

    from resources.lib.youtube import history
    told = []
    monkeypatch.setattr(history, 'publish', lambda video_id, path, report=True, watch_later=False: told.append(
        {'report': report, 'watch_later': watch_later}))
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'report_history', True)
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'watch_later_remove_watched', True)
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'rate_after_playback', False)
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    play(SignedInPlayerApi(resp), monkeypatch, query=query)
    return told


def test_incognito_play_leaves_the_watch_history_and_watch_later_alone(monkeypatch):
    """#1716: browser extensions add incognito=true from a private window, as version 7 took it."""
    assert published(monkeypatch, '&wl=1') == [{'report': True, 'watch_later': True}]
    for value in ('true', '1'):
        xbmcplugin.RESOLVED.clear()
        assert published(monkeypatch, '&wl=1&incognito=' + value) == []  # nothing to tell it


def test_incognito_play_still_asks_for_a_rating_when_that_is_on(monkeypatch):
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'rate_after_playback', True)
    from test_mpd import FORMATS

    from resources.lib.youtube import history
    told = []
    monkeypatch.setattr(history, 'publish', lambda video_id, path, report=True, watch_later=False: told.append(
        (report, watch_later)))
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    play(SignedInPlayerApi(resp), monkeypatch, query='&incognito=true')
    assert told == [(False, False)]


def test_an_incognito_playlist_plays_each_video_incognito(monkeypatch):
    import xbmc
    added = []

    class Recording(xbmc.PlayList):
        def add(self, url, listitem=None):
            added.append(url)
    monkeypatch.setattr(xbmc, 'PlayList', Recording)
    monkeypatch.setattr(xbmc.Player, 'play', lambda self, *args, **kwargs: None, raising=False)
    router.Plugin._play_videos([('aaaaaaaaaaa', 'A', ''), ('bbbbbbbbbbb', 'B', '')], incognito=True)
    assert added == [router.url_for('play', v=v, incognito=1) for v in ('aaaaaaaaaaa', 'bbbbbbbbbbb')]
    kwargs = []
    monkeypatch.setattr(router.Plugin, '_playlist_videos', lambda self, playlist_id: [video('aaaaaaaaaaa')])
    monkeypatch.setattr(router.Plugin, '_play_videos', staticmethod(lambda videos, position=0, **kw: kwargs.append(kw)))
    run('play_playlist', '?list=PLx&incognito=1').play_playlist()
    assert kwargs == [{'watch_later': False, 'incognito': True, 'resume': False}]


def test_play_live_uses_hls_from_the_live_edge(monkeypatch):
    """YouTube keeps about the last hour of a live stream; starting at the start of that put it an hour behind."""
    resp = {'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'},
            'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and li.path.endswith('x.m3u8') and li.mime == 'application/vnd.apple.mpegurl'
    assert 'inputstream.adaptive.play_timeshift_buffer' not in li.properties
    assert li.properties['inputstream.adaptive.stream_selection_type'] == 'fixed-res'


def test_play_leaves_the_choice_of_a_videos_quality_to_isa(monkeypatch):
    from test_mpd import FORMATS
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and 'inputstream.adaptive.stream_selection_type' not in li.properties


@pytest.mark.parametrize('setting, selection', [
    (1, 'adaptive'), (2, 'manual-osd'), (3, 'fixed-res'), (4, 'ask-quality'),
])
def test_play_tells_isa_the_stream_selection_the_setting_names(monkeypatch, setting, selection):
    """chillbo: ISA's Adaptive mode lists only each codec's best resolution in the player's video settings; Manual OSD
    lists them all."""
    from test_mpd import FORMATS
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.STREAM_SELECTION, setting)
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and li.properties['inputstream.adaptive.stream_selection_type'] == selection


def test_live_streams_keep_fixed_resolution_whatever_the_setting(monkeypatch):
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.STREAM_SELECTION, 2)
    resp = {'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'},
            'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    ok, li = play(PlayerApi(resp), monkeypatch)
    assert ok and li.properties['inputstream.adaptive.stream_selection_type'] == 'fixed-res'


def test_play_live_from_the_start_when_asked(monkeypatch):
    resp = {'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'},
            'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    ok, li = play(PlayerApi(resp), monkeypatch, query='&from_start=1')
    assert ok and li.properties['inputstream.adaptive.play_timeshift_buffer'] == 'true'


class NoManifestApi(PlayerApi):
    """An Android response, which gives a video no HLS, and what the client asked for its HLS answers."""

    def __init__(self, other):
        from test_mpd import FORMATS
        super().__init__({'streamingData': {'adaptiveFormats': FORMATS},
                          'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}})
        self.other = other
        self.asked = []

    def player_as(self, video_id, client_key):
        self.asked.append(client_key)
        return self.other, {'key': client_key, 'ua': 'iOS UA/1.0'}


def test_a_video_without_the_service_plays_the_ios_clients_hls(monkeypatch):
    """The Android client gives HLS for live streams only; without the service there's no DASH manifest to play."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'max_quality', 1080)
    api = NoManifestApi({'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'}})
    ok, li = play(api, monkeypatch, port='')
    assert ok and api.asked == ['ios'] and li.path == 'https://manifest.googlevideo.com/x.m3u8'
    assert li.mime == 'application/vnd.apple.mpegurl'
    assert li.properties['inputstream.adaptive.stream_headers'] == 'User-Agent=iOS%20UA/1.0'
    assert li.properties['inputstream.adaptive.chooser_resolution_max'] == '1080p'


def test_a_video_without_the_service_or_any_hls_fails(monkeypatch):
    for other in (None, {'streamingData': {}}):
        xbmcplugin.RESOLVED.clear()
        ok, _ = play(NoManifestApi(other), monkeypatch, port='')
        assert not ok


def test_a_video_with_a_manifest_asks_no_other_client(monkeypatch):
    api = NoManifestApi(None)
    ok, li = play(api, monkeypatch)
    assert ok and api.asked == [] and li.path.endswith('/mpd/abcdefghijk.mpd')


DEMUXED = 'https://manifest.googlevideo.com/api/manifest/hls_variant/id/x.1/demuxed/1/maudio/1/file/index.m3u8'
MUXED = 'https://manifest.googlevideo.com/api/manifest/hls_variant/id/x.1/maudio/1/file/index.m3u8'


class LiveApi(PlayerApi):
    """An Apple client's live stream with its sound apart, and what the Android client answers."""

    def __init__(self, android):
        super().__init__({'streamingData': {'hlsManifestUrl': DEMUXED},
                          'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}})
        self.android = android
        self.asked = []

    def player(self, video_id):
        return self.resp, {'key': 'visionos', 'ua': 'Apple UA/1.0'}

    def player_as(self, video_id, client_key):
        self.asked.append(client_key)
        return self.android, {'key': client_key, 'ua': 'Android UA/1.0'}


def test_play_live_with_its_sound_apart_plays_the_android_stream(monkeypatch):
    """Kodi 21's inputstream.adaptive plays the video of a demuxed live HLS (packed audio renditions) but not
    its sound; the Android client's variants carry the sound in their own segments."""
    api = LiveApi({'streamingData': {'hlsManifestUrl': MUXED},
                   'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}})
    ok, li = play(api, monkeypatch)
    assert api.asked == ['android']
    assert ok and li.path == MUXED
    assert li.properties['inputstream.adaptive.stream_headers'] == 'User-Agent=Android%20UA/1.0'


def test_play_live_keeps_its_stream_when_android_has_no_better(monkeypatch):
    for android in (None, {'streamingData': {'hlsManifestUrl': DEMUXED},
                           'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}):
        xbmcplugin.RESOLVED.clear()
        ok, li = play(LiveApi(android), monkeypatch)
        assert ok and li.path == DEMUXED


def test_play_live_without_its_sound_apart_asks_no_other_client(monkeypatch):
    api = LiveApi(None)
    api.resp['streamingData']['hlsManifestUrl'] = MUXED
    ok, li = play(api, monkeypatch)
    assert api.asked == [] and ok and li.path == MUXED


def test_play_without_streams_fails_with_youtubes_reason(monkeypatch):
    from resources.lib.youtube.innertube import InnerTubeError
    ok, _ = play(PlayerApi(error=InnerTubeError('Video unavailable')), monkeypatch)
    assert not ok
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'Video unavailable'


def sign_in(monkeypatch, polls, expires_in=1800, verification_url='https://www.google.com/device'):
    """Run the sign-in flow with the dialog left open and auth.poll_token returning each poll in turn."""
    import xbmc

    from resources.lib.youtube import auth
    added = []
    monkeypatch.setattr(xbmcgui.DialogProgress, 'iscanceled', lambda self: False)
    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', lambda self, timeout=0: False)
    code = {'device_code': 'D', 'user_code': 'ABC-DEF', 'verification_url': verification_url,
            'interval': 0, 'expires_in': expires_in}
    monkeypatch.setattr(auth, 'request_device_code', lambda: {k: v for k, v in code.items() if v is not None})
    pending = list(polls)
    monkeypatch.setattr(auth, 'poll_token', lambda device_code: pending.pop(0) if pending else None)
    monkeypatch.setattr(auth, 'add_account', lambda token: added.append(token) or 'acct')
    monkeypatch.setattr(auth, 'rename_account', lambda account_id, name: None)
    monkeypatch.setattr(router.InnerTube, 'account_name', lambda self: 'Viewer')
    run('account/sign_in').sign_in()
    return added


def test_sign_in_adds_the_account_once_approved(monkeypatch, english):
    english(30112)
    assert sign_in(monkeypatch, [None, None, {'access_token': 'T'}]) == [{'access_token': 'T'}]
    assert 'Viewer' in xbmcgui.NOTIFICATIONS[-1][1]


def test_sign_in_stops_when_the_code_expires(monkeypatch):
    assert sign_in(monkeypatch, [], expires_in=0) == []
    assert xbmcgui.NOTIFICATIONS


def test_sign_in_shows_a_qr_code_of_the_address_as_given(monkeypatch):
    made, shown = [], []
    monkeypatch.setattr(router.qr, 'image', lambda text: made.append(text) or '/tmp/qr.png')
    monkeypatch.setattr(router.qr.Dialog, 'create', lambda self, heading, message='': shown.append(self.qr_png))
    assert sign_in(monkeypatch, [{'access_token': 'T'}]) == [{'access_token': 'T'}]
    assert made == ['https://www.google.com/device'] and shown == ['/tmp/qr.png']


def test_sign_in_has_no_qr_code_without_an_address(monkeypatch):
    made = []
    monkeypatch.setattr(router.qr, 'image', lambda text: made.append(text) or '/tmp/qr.png')
    assert sign_in(monkeypatch, [{'access_token': 'T'}], verification_url=None) == [{'access_token': 'T'}]
    assert made == []


def test_bot_check_gets_its_own_message():
    from resources.lib.youtube.innertube import InnerTubeError
    message = router._player_error_message(InnerTubeError("Sign in to confirm you're not a bot", bot_check=True))
    assert message == 'str30183'  # the stub's stand-in for the string that names the VPN


def test_members_only_gets_its_own_message():
    from resources.lib.youtube.innertube import InnerTubeError
    message = router._player_error_message(InnerTubeError('Join this channel...', members_only=True))
    assert message == 'str30393'


def test_other_playability_reasons_are_shown_as_given():
    from resources.lib.youtube.innertube import InnerTubeError
    assert router._player_error_message(InnerTubeError('Video unavailable')) == 'Video unavailable'


def choose_play(api, monkeypatch, pick):
    """Play with ?choose=1, the quality dialog answering `pick` (an index, -1 to cancel); returns the
    resolved item and the labels the dialog offered."""
    offered = []

    def select(self, heading, items, preselect=-1, **kwargs):
        offered.extend(items)
        return pick
    monkeypatch.setattr(xbmcgui.Dialog, 'select', select)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    plugin = run('play', '?v=abcdefghijk&choose=1')
    plugin.api = api
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    return ok, li, offered


def test_play_choose_quality_serves_only_the_chosen_one(monkeypatch):
    import xbmcaddon
    from test_mpd import FORMATS
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'allow_hdr', True)
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, li, offered = choose_play(PlayerApi(resp), monkeypatch, 4)
    assert offered == ['2160p HDR • str30058 • 337 kbps', '2160p • str30058 • 313 kbps',
                       '1080p • str30059 • 399 kbps', '1080p • str30058 • 248 kbps',
                       '1080p • str30060 • 137 kbps']
    assert ok and li.mime == 'application/dash+xml'
    from resources.lib.youtube import kodi
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        manifest = handle.read()
    assert 'id="137"' in manifest  # the 1080p H.264 stream, and no other video
    assert 'height="2160"' not in manifest and 'id="248"' not in manifest and 'id="399"' not in manifest


def test_play_choose_quality_cancelled_plays_nothing(monkeypatch):
    from test_mpd import FORMATS
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    ok, _, _ = choose_play(PlayerApi(resp), monkeypatch, -1)
    assert not ok and not xbmcgui.NOTIFICATIONS


def test_play_choose_quality_of_a_live_stream_plays_one_variant(monkeypatch):
    from test_hls import MASTER

    from resources.lib.youtube import http
    url = 'https://manifest.googlevideo.com/api/manifest/hls_variant/id/x/file/index.m3u8'
    monkeypatch.setattr(http, 'request', lambda u, headers=None, **kw: (200, MASTER.encode()))
    resp = {'streamingData': {'hlsManifestUrl': url}, 'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    ok, li, offered = choose_play(PlayerApi(resp), monkeypatch, 1)
    assert offered == ['1080p • 6.8 Mbps', '720p60 • 4.5 Mbps', '144p • 290 kbps']
    assert ok and li.path == 'http://127.0.0.1:50152/hls/abcdefghijk.m3u8'
    assert li.mime == 'application/vnd.apple.mpegurl'
    from resources.lib.youtube import kodi
    with open(kodi.temp_file('abcdefghijk.m3u8'), encoding='utf-8') as handle:
        served = handle.read()
    assert 'itag/233' in served and 'itag/300' in served and 'itag/301' not in served


def menu_item(**extra):
    return dict({'live': False, 'short': False, 'channel': 'C'}, **extra)


def test_every_switchable_menu_entry_has_a_setting_option():
    """The entries the menu_hidden setting can leave out are those settings.xml offers, in the same order."""
    import os
    import xml.etree.ElementTree as ET
    path = os.path.join(os.path.dirname(router.__file__), '..', '..', 'settings.xml')
    setting = next(s for s in ET.parse(path).getroot().iter('setting') if s.get('id') == router.MENU_SETTING)
    assert tuple(o.text for o in setting.iter('option')) == router.MENU_ENTRIES
    keys = {key for key, _ in router._video_menu_entries(menu_item(), 'abcdefghijk', 'UCc', signed_in=True,
                                                         subscribed=set(), local=set())}
    keys |= {key for key, _ in router._video_menu_entries(menu_item(live=True), 'abcdefghijk', None)}
    keys.add('favourite')  # added by _video_menu, given the favourites (see favourite_entry)
    assert keys - {None} == set(router.MENU_ENTRIES)


def test_video_menu_leaves_out_the_entries_the_setting_names():
    xbmcaddon.SETTINGS[router.MENU_SETTING] = 'related|chapters|play_mode|nonsense'
    hidden = router.hidden_menu_entries()
    assert hidden == {'related', 'chapters', 'play_mode'}
    full = router._video_menu(menu_item(), 'abcdefghijk', 'UCc')
    menu = router._video_menu(menu_item(), 'abcdefghijk', 'UCc', hidden=hidden)
    left_out = [label for label, _ in full if (label, _) not in menu]
    assert left_out == ['str30240', 'str30104', 'str30139'] and menu[0][0] == 'str30184'


def test_nothing_is_left_out_by_default():
    assert router.hidden_menu_entries() == frozenset()


def test_listed_videos_follow_the_menu_setting(monkeypatch):
    xbmcaddon.SETTINGS[router.MENU_SETTING] = 'related'
    plugin = run('browse', '?id=FEtopics')
    plugin._render_items([video('aaaaaaaaaaa')])
    _, li, _ = xbmcplugin.ITEMS[-1]
    assert not any('related' in action for _, action in li.context_menu)
    assert any('choose=1' in action for _, action in li.context_menu)


def test_video_menu_offers_play_at_a_chosen_quality():
    from resources.lib.youtube import router
    menu = router._video_menu({'live': True, 'short': False, 'channel': 'C'}, 'abcdefghijk', None)
    assert menu[0] == ('str30184', 'PlayMedia(plugin://plugin.video.youtube/play/?v=abcdefghijk&choose=1)')
    upcoming = router._video_menu({'live': False, 'short': False, 'upcoming': 'Upcoming', 'channel': 'C'},
                                  'abcdefghijk', None)
    assert all('choose=1' not in action for _, action in upcoming)


def test_video_menu_offers_play_from_the_start_for_live_streams_only():
    from resources.lib.youtube import router
    entry = ('str30344', 'PlayMedia(plugin://plugin.video.youtube/play/?v=abcdefghijk&from_start=1)')
    assert entry in router._video_menu({'live': True, 'short': False, 'channel': 'C'}, 'abcdefghijk', None)
    for item in ({'live': False, 'short': False, 'channel': 'C'},
                 {'live': False, 'short': False, 'upcoming': 'Upcoming', 'channel': 'C'}):
        assert entry not in router._video_menu(item, 'abcdefghijk', None)


def test_video_listings_offer_date_duration_channel_and_watched_sorts():
    plugin = run('browse', '?id=VLPLx')
    plugin.descriptions.remember('a', 'About a', '2026-09-12', save=False)
    plugin.descriptions.remember('c', 'About c', '2026-09-12', {'u': '2026-09-12T16:05:00Z', 'w': 1}, save=False)
    items = plugin._render_items([video('a'), video('b'), video('c')], browse_id='VLPLx')
    plugin._finish_listing(items)
    dated = {url[-1]: li.datetime for url, li, _ in xbmcplugin.ITEMS if url[-1] in 'ac'}
    # The exact upload time when it was read; else noon, so the date shows as that day west of UTC too.
    assert dated == {'a': '2026-09-12T12:00:00Z', 'c': '2026-09-12T16:05:00Z'}
    assert xbmcplugin.SORTS == [xbmcplugin.SORT_METHOD_UNSORTED, xbmcplugin.SORT_METHOD_LABEL,
                                xbmcplugin.SORT_METHOD_DATE, xbmcplugin.SORT_METHOD_DURATION,
                                xbmcplugin.SORT_METHOD_STUDIO, xbmcplugin.SORT_METHOD_PLAYCOUNT]


def test_date_sort_is_left_out_when_no_upload_date_is_known():
    plugin = run('browse', '?id=VLPLx')
    plugin._finish_listing(plugin._render_items([video('c')], browse_id='VLPLx'))
    assert xbmcplugin.SORT_METHOD_DATE not in xbmcplugin.SORTS
    assert xbmcplugin.SORT_METHOD_DURATION in xbmcplugin.SORTS


def test_folder_only_listings_sort_by_order_or_title():
    run('browse', '?id=FEchannels')._finish_listing([{'kind': 'folder'}])
    assert xbmcplugin.SORTS == [xbmcplugin.SORT_METHOD_UNSORTED, xbmcplugin.SORT_METHOD_LABEL]


def test_video_menu_offers_play_audio_only_except_for_live_and_upcoming():
    from resources.lib.youtube import router
    menu = router._video_menu({'live': False, 'short': False, 'channel': 'C'}, 'abcdefghijk', None)
    assert ('str30240', 'RunPlugin(plugin://plugin.video.youtube/play_as/?v=abcdefghijk&mode=audio)') in menu
    for item in ({'live': True, 'short': False, 'channel': 'C'},
                 {'live': False, 'short': False, 'upcoming': 'Upcoming', 'channel': 'C'}):
        assert all('play_as' not in action for _, action in router._video_menu(item, 'abcdefghijk', None))


def test_play_audio_only_serves_a_manifest_without_video(monkeypatch):
    from test_mpd import FORMATS

    from resources.lib.youtube import http, kodi
    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    plugin = run('play', '?v=abcdefghijk&audio=1')
    plugin.api = PlayerApi(resp)
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    assert ok and li.path == 'http://127.0.0.1:50152/mpd/abcdefghijk.mpd' and li.mime == 'application/dash+xml'
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        manifest = handle.read()
    assert 'contentType="audio"' in manifest and 'contentType="video"' not in manifest


def test_play_audio_only_of_a_live_stream_plays_it_as_usual(monkeypatch):
    url = 'https://manifest.googlevideo.com/api/manifest/hls_variant/id/x/file/index.m3u8'
    resp = {'streamingData': {'hlsManifestUrl': url}, 'videoDetails': {'videoId': 'abcdefghijk', 'isLive': True}}
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    plugin = run('play', '?v=abcdefghijk&audio=1')
    plugin.api = PlayerApi(resp)
    plugin.play()
    [(ok, li)] = xbmcplugin.RESOLVED
    assert ok and li.mime == 'application/vnd.apple.mpegurl'


def test_audio_only_setting_swaps_the_menu_entry_for_play_with_video():
    from resources.lib.youtube import router
    xbmcaddon.SETTINGS['audio_only'] = True
    menu = router._video_menu({'live': False, 'short': False, 'channel': 'C'}, 'abcdefghijk', None)
    assert ('str30258', 'RunPlugin(plugin://plugin.video.youtube/play_as/?v=abcdefghijk&mode=video)') in menu
    assert all('mode=audio' not in action for _, action in menu)


def test_audio_only_setting_plays_sound_unless_asked_for_the_picture(monkeypatch):
    from test_mpd import FORMATS

    from resources.lib.youtube import http, kodi

    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    xbmcaddon.SETTINGS['audio_only'] = True

    def manifest_for(query):
        xbmcplugin.reset()
        plugin = run('play', query)
        plugin.api = PlayerApi(resp)
        plugin.play()
        [(ok, _)] = xbmcplugin.RESOLVED
        assert ok
        with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
            return handle.read()

    assert 'contentType="video"' not in manifest_for('?v=abcdefghijk')
    assert 'contentType="video"' in manifest_for('?v=abcdefghijk&video=1')


def test_play_urls_put_a_slash_before_the_query():
    """Kodi looks a listed item's watched state and resume point up by the URL up to the '?', and files
    them under that path with a slash added: without the slash here, they never match."""
    assert router.url_for('play', v='abcdefghijk') == 'plugin://plugin.video.youtube/play/?v=abcdefghijk'
    assert router.url_for('tv') == 'plugin://plugin.video.youtube/tv'
    assert router.url_for('', q='x') == 'plugin://plugin.video.youtube/?q=x'


def test_watch_later_is_offered_when_signed_in():
    item = {'upcoming': None, 'live': False, 'short': False, 'channel': 'C'}
    save = 'RunPlugin(%s)' % router.url_for('watch_later', v='abcdefghijk')
    remove = 'RunPlugin(%s)' % router.url_for('watch_later', v='abcdefghijk', remove=1)
    assert save not in [a for _, a in router._video_menu(item, 'abcdefghijk', None)]
    assert save in [a for _, a in router._video_menu(item, 'abcdefghijk', None, signed_in=True)]
    assert remove in [a for _, a in router._video_menu(item, 'abcdefghijk', None, signed_in=True,
                                                       in_watch_later=True)]


@pytest.mark.parametrize('query, action', [
    ('?v=abcdefghijk', {'action': 'ACTION_ADD_VIDEO', 'addedVideoId': 'abcdefghijk'}),
    ('?v=abcdefghijk&remove=1', {'action': 'ACTION_REMOVE_VIDEO_BY_VIDEO_ID', 'removedVideoId': 'abcdefghijk'}),
])
def test_watch_later_edits_the_wl_playlist(monkeypatch, query, action):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (endpoint, body)) or {})
    run('watch_later', query).dispatch()
    assert sent == [('browse/edit_playlist', {'playlistId': 'WL', 'actions': [action]})]


def test_save_to_playlist_is_offered_when_signed_in():
    item = {'upcoming': None, 'live': False, 'short': False, 'channel': 'C'}
    save = 'RunPlugin(%s)' % router.url_for('playlist/save', v='abcdefghijk')
    assert save not in [a for _, a in router._video_menu(item, 'abcdefghijk', None)]
    assert save in [a for _, a in router._video_menu(item, 'abcdefghijk', None, signed_in=True)]


@pytest.mark.parametrize('playlist_id, offered', [('PLmine', True), ('WL', False)])
def test_remove_from_playlist_is_offered_for_an_entry_of_an_own_playlist(playlist_id, offered):
    """Watch later keeps its own Remove entry, so only other playlists get this one."""
    item = {'upcoming': None, 'live': False, 'short': False, 'channel': 'C',
            'playlist_entry': {'playlist_id': playlist_id, 'set_video_id': 'ABC123'}}
    remove = 'RunPlugin(%s)' % router.url_for('playlist/remove', list=playlist_id, sv='ABC123')
    assert remove not in [a for _, a in router._video_menu(item, 'abcdefghijk', None)]
    assert (remove in [a for _, a in router._video_menu(item, 'abcdefghijk', None, signed_in=True)]) == offered


def _playlist_options(*playlists):
    """A playlist/get_add_to_playlist reply: (id, title, contains) for each playlist."""
    return {'contents': [{'addToPlaylistRenderer': {'playlists': [
        {'playlistAddToOptionRenderer': {'playlistId': pid, 'title': {'simpleText': title},
                                         'containsSelectedVideos': 'ALL' if contains else 'NONE'}}
        for pid, title, contains in playlists]}}]}


def test_add_to_playlist_options_are_parsed():
    resp = _playlist_options(('WL', 'Watch later', False), ('PLa', 'A', True))
    assert parser.add_to_playlist_options(resp) == [
        {'id': 'WL', 'title': 'Watch later', 'contains': False}, {'id': 'PLa', 'title': 'A', 'contains': True}]


def test_save_to_playlist_adds_and_removes_by_the_ticks(monkeypatch):
    """PLa holds it and stays ticked, PLb holds it and is unticked, PLc lacks it and is ticked; Watch later
    isn't offered (it has its own entry)."""
    sent = []
    offered = []

    def post(self, endpoint, body, client, **kw):
        sent.append((endpoint, body))
        if endpoint == 'playlist/get_add_to_playlist':
            return _playlist_options(('WL', 'Watch later', False), ('PLa', 'A', True), ('PLb', 'B', True),
                                     ('PLc', 'C', False))
        return {}

    def multiselect(self, heading, options, preselect=None, **kwargs):
        offered.append((options, preselect))
        return [0, 2]

    monkeypatch.setattr(router.InnerTube, '_post', post)
    monkeypatch.setattr(xbmcgui.Dialog, 'multiselect', multiselect)
    run('playlist/save', '?v=abcdefghijk').dispatch()
    assert offered == [(['A', 'B', 'C'], [0, 1])]
    assert sent[1:] == [
        ('browse/edit_playlist', {'playlistId': 'PLc', 'actions': [
            {'action': 'ACTION_ADD_VIDEO', 'addedVideoId': 'abcdefghijk'}]}),
        ('browse/edit_playlist', {'playlistId': 'PLb', 'actions': [
            {'action': 'ACTION_REMOVE_VIDEO_BY_VIDEO_ID', 'removedVideoId': 'abcdefghijk'}]}),
    ]


def test_save_to_playlist_says_nothing_when_the_ticks_are_unchanged(monkeypatch):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        endpoint) or _playlist_options(('PLa', 'A', True), ('PLb', 'B', False)))
    monkeypatch.setattr(xbmcgui.Dialog, 'multiselect', lambda self, heading, options, preselect=None, **kw: [0])
    run('playlist/save', '?v=abcdefghijk').dispatch()
    assert sent == ['playlist/get_add_to_playlist']
    assert xbmcgui.NOTIFICATIONS == []


def test_save_to_playlist_changes_nothing_when_cancelled(monkeypatch):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        endpoint) or _playlist_options(('PLa', 'A', False)))
    run('playlist/save', '?v=abcdefghijk').dispatch()  # the stub's multiselect is cancelled
    assert sent == ['playlist/get_add_to_playlist']


def test_save_to_playlist_says_so_when_there_are_no_playlists(monkeypatch):
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: _playlist_options(
        ('WL', 'Watch later', False)))
    del xbmcgui.NOTIFICATIONS[:]
    run('playlist/save', '?v=abcdefghijk').dispatch()
    assert [message for _, message, _ in xbmcgui.NOTIFICATIONS] == ['str30279']


def test_remove_from_playlist_removes_the_listed_entry(monkeypatch):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (endpoint, body)) or {})
    run('playlist/remove', '?list=PLmine&sv=ABC123').dispatch()
    assert sent == [('browse/edit_playlist', {'playlistId': 'PLmine', 'actions': [
        {'action': 'ACTION_REMOVE_VIDEO', 'setVideoId': 'ABC123'}]})]


def test_subscribe_is_offered_for_the_channel_when_signed_in():
    item = {'upcoming': None, 'live': False, 'short': False, 'channel': 'C'}
    channel = 'UCaaaaaaaaaaaaaaaaaaaaaa'
    subscribe = 'RunPlugin(%s)' % router.url_for('subscribe', id=channel, name='C')
    unsubscribe = 'RunPlugin(%s)' % router.url_for('subscribe', id=channel, name='C', remove=1)
    assert subscribe not in [a for _, a in router._video_menu(item, 'abcdefghijk', channel)]
    assert router._video_menu(item, 'abcdefghijk', channel, signed_in=True, subscribed=set())[-1][1] == subscribe
    assert router._video_menu(item, 'abcdefghijk', channel, signed_in=True,
                              subscribed={channel})[-1][1] == unsubscribe


def test_channel_tiles_offer_subscribe_when_signed_in():
    channel = 'UCaaaaaaaaaaaaaaaaaaaaaa'
    tile = {'kind': 'channel', 'title': 'C', 'target': {'type': 'browse', 'browse_id': channel}}
    labels = [label for label, _ in router._folder_menu(tile)]
    assert 'str30266' not in labels and 'str30267' not in labels
    assert router._folder_menu(tile, set())[-1][1] == 'RunPlugin(%s)' % router.url_for(
        'subscribe', id=channel, name='C')
    assert router._folder_menu(tile, {channel})[-1][0] == 'str30267'


def test_subscriptions_come_from_the_subscriptions_pages_channel_tabs(monkeypatch):
    from resources.lib.youtube import kodi, pages
    kodi.Cache.prune(0)
    fetched = []
    monkeypatch.setattr(pages.Pages, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or {})
    monkeypatch.setattr(pages.parser, 'parse_page', lambda resp: {'tabs': [
        {'title': 'All', 'channel_id': ''}, {'title': 'C', 'channel_id': 'UCaaaaaaaaaaaaaaaaaaaaaa'}]})
    p = pages.Pages(router.InnerTube())
    assert p.subscribed() == {'UCaaaaaaaaaaaaaaaaaaaaaa'}
    assert p.subscribed() == {'UCaaaaaaaaaaaaaaaaaaaaaa'}  # kept: the big page is read once
    assert fetched == [{'ep': 'browse', 'id': 'FEsubscriptions'}]


@pytest.mark.parametrize('query, endpoint', [
    ('?id=UCaaaaaaaaaaaaaaaaaaaaaa&name=C', 'subscription/subscribe'),
    ('?id=UCaaaaaaaaaaaaaaaaaaaaaa&name=C&remove=1', 'subscription/unsubscribe'),
])
def test_subscribe_sends_the_channel(monkeypatch, query, endpoint):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (endpoint, body)) or {})
    monkeypatch.setattr(xbmcgui.Dialog, 'yesno', lambda self, *args, **kwargs: True)
    run('subscribe', query).dispatch()
    assert sent == [(endpoint, {'channelIds': ['UCaaaaaaaaaaaaaaaaaaaaaa']})]


def test_unsubscribe_asks_first(monkeypatch):
    sent = []
    monkeypatch.setattr(router.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        endpoint) or {})
    monkeypatch.setattr(xbmcgui.Dialog, 'yesno', lambda self, *args, **kwargs: False)
    run('subscribe', '?id=UCaaaaaaaaaaaaaaaaaaaaaa&name=C&remove=1').dispatch()
    assert sent == []


def test_play_as_plays_the_listed_url_so_the_resume_point_is_shared(monkeypatch):
    """Kodi keeps a resume point per play URL; audio or video, the video plays its listed URL from where it
    was left off, and the way to play it goes beside it."""
    from resources.lib.youtube import playback
    played = []
    monkeypatch.setattr(xbmc, 'executebuiltin', played.append)
    run('play_as', '?v=abcdefghijk&mode=audio').dispatch()
    assert played == ['PlayMedia(%s,resume)' % router.url_for('play', v='abcdefghijk')]
    assert playback.take_mode('bcdefghijkl') is None  # asked for another video: not this one's
    playback.request_mode('abcdefghijk', 'audio')
    assert playback.take_mode('abcdefghijk') == 'audio' and playback.take_mode('abcdefghijk') is None


def test_a_mode_asked_for_by_a_menu_decides_how_the_listed_url_plays(monkeypatch):
    from test_mpd import FORMATS

    from resources.lib.youtube import http, kodi, playback
    def offline(url, headers=None, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    resp = {'streamingData': {'adaptiveFormats': FORMATS}, 'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}}
    playback.request_mode('abcdefghijk', 'audio')
    plugin = run('play', '?v=abcdefghijk')
    plugin.api = PlayerApi(resp)
    plugin.play()
    with open(kodi.temp_file('abcdefghijk.mpd'), encoding='utf-8') as handle:
        assert 'contentType="video"' not in handle.read()


def test_related_videos_load_several_pages_as_one_list(monkeypatch):
    """The watch page offers related videos in rows of three, about 30 a page; one listing holds
    RELATED_PAGES pages and continues with Next page."""
    def watch_page(number):
        rows = [{'title': '', 'items': [video('%02d%02dxxxxxxx' % (number, row * 3 + n)) for n in range(3)],
                 'continuation': None, 'shorts': False, 'endpoint': None} for row in range(2)]
        return {'header': None, 'tabs': [], 'shelves': rows, 'continuation': 'T%d' % (number + 1)}
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc)
        return desc
    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    monkeypatch.setattr(parser, 'parse_page', lambda desc: watch_page(int(desc.get('ctoken', 'T1')[1:])))
    run('related', '?v=abcdefghijk').dispatch()
    assert fetched[0] == {'ep': 'next', 'v': 'abcdefghijk'}
    assert [d.get('ctoken') for d in fetched[1:]] == ['T2', 'T3', 'T4', 'T5']
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    assert sum('/play/' in u for u in urls) == 6 * router.RELATED_PAGES
    assert urls[-1] == router.url_for('related', v='abcdefghijk', ctoken='T6', n=2)


def test_every_listed_item_offers_refresh_which_reloads_from_youtube(monkeypatch):
    """Pages are cached for a while, so Refresh drops the cache before reloading the listing."""
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        {'title': '', 'items': [video('aaaaaaaaaaa')], 'continuation': 'MORE', 'shorts': False, 'endpoint': None}]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=FEsubscriptions').dispatch()
    assert len(xbmcplugin.ITEMS) == 2  # the video and Next page
    assert all(li.context_menu[-1] == ('str30272', 'RunPlugin(%s)' % router.url_for('refresh'))
               for _, li, _ in xbmcplugin.ITEMS)

    pruned, builtins = [], []
    monkeypatch.setattr(router.kodi.Cache, 'prune', lambda max_age=86400: pruned.append(max_age))
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    run('refresh').dispatch()
    assert pruned == [0] and builtins == ['Container.Refresh']


def test_videos_from_watch_later_play_flagged_for_removal_once_watched(monkeypatch):
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        {'title': '', 'items': [video('aaaaaaaaaaa')], 'continuation': None, 'shorts': False, 'endpoint': None}]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    run('browse', '?id=VLWL').dispatch()
    assert xbmcplugin.ITEMS[-1][0] == router.url_for('play', v='aaaaaaaaaaa', wl=1)
    xbmcplugin.reset()
    run('browse', '?id=VLPLx').dispatch()
    assert xbmcplugin.ITEMS[-1][0] == router.url_for('play', v='aaaaaaaaaaa')

    # Play all of Watch later queues them flagged too.
    playlist_items(monkeypatch, ['a', 'b'])
    router.Plugin(['plugin://plugin.video.youtube/play_playlist', '1', '?list=WL']).dispatch()
    queue = [url for url, _ in xbmc.Player.PLAYED[-1].items]
    assert queue == [router.url_for('play', v=v, wl=1) for v in 'ab']


@pytest.mark.parametrize('route, query, entry', [
    ('page', '?ep=browse&ctoken=T2&bid=VLWL', None),  # Watch later's Next page
    ('shelf', '?src=%7B%22ep%22%3A+%22browse%22%2C+%22id%22%3A+%22FElibrary%22%7D&i=0', 'WL'),  # Library's row
])
def test_watch_later_videos_offer_removal_past_its_first_page(monkeypatch, route, query, entry):
    item = video('aaaaaaaaaaa')
    if entry:
        item['playlist_entry'] = {'playlist_id': entry, 'set_video_id': 'ABC123'}
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        {'title': 'Watch later', 'items': [item], 'continuation': None, 'shorts': False, 'endpoint': None}]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    monkeypatch.setattr(router.InnerTube, 'signed_in', lambda self: True)
    run(route, query).dispatch()
    url, li, _ = xbmcplugin.ITEMS[-1]
    assert url == router.url_for('play', v='aaaaaaaaaaa', wl=1)
    assert router.watch_later_entry('aaaaaaaaaaa', remove=True) in li.context_menu


@pytest.mark.parametrize('setting, anywhere, flagged, expected', [
    (True, False, True, True), (False, False, True, False), (True, False, False, False),
    (True, True, False, 'check'), (True, True, True, True), (False, True, False, False)])
def test_play_tells_the_service_it_came_from_watch_later(monkeypatch, setting, anywhere, flagged, expected):
    from test_mpd import FORMATS

    from resources.lib.youtube import history

    class SignedIn(PlayerApi):
        def signed_in(self):
            return True
    xbmcaddon.SETTINGS.update(report_history=True, watch_later_remove_watched=setting,
                              watch_later_remove_anywhere=anywhere)
    published = []
    monkeypatch.setattr(history, 'publish', lambda *args, **kwargs: published.append(kwargs))
    monkeypatch.setitem(xbmcgui._PROPERTIES, 'youtube.port', '50152')
    plugin = run('play', '?v=abcdefghijk' + ('&wl=1' if flagged else ''))
    plugin.api = SignedIn({'streamingData': {'adaptiveFormats': FORMATS},
                           'videoDetails': {'videoId': 'abcdefghijk', 'title': 'T'}})
    from resources.lib.youtube import http
    monkeypatch.setattr(http, 'request', lambda url, headers=None, **kwargs: (_ for _ in ()).throw(
        http.HTTPError(0, b'', url)))
    plugin.play()
    assert published == [{'report': True, 'watch_later': expected}]



def test_library_starts_with_your_videos_when_signed_in(monkeypatch):
    """Your videos (YouTube's My videos page) heads Library, and can go in the main menu; signed out, it's left out."""
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': []}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)
    monkeypatch.setattr(router.Plugin, '_signed_in', lambda self: True)
    run('browse', '?id=FElibrary').dispatch()
    url, li, folder = xbmcplugin.ITEMS[0]
    assert folder and url == router.url_for('browse', id='FEmy_videos', title='str30331')
    assert li.getProperty('SpecialSort') == ''  # first, but sorted with the others (#1740)
    assert li.has_video_tag  # Kodi gives no overlay without one (#1767)
    assert ('str30106', 'RunPlugin(%s)' % router.url_for('pin', id='FEmy_videos', title='str30331', label=30331)) \
        in li.context_menu
    xbmcplugin.reset()
    monkeypatch.setattr(router.Plugin, '_signed_in', lambda self: False)
    run('browse', '?id=FElibrary').dispatch()
    assert not [u for u, _, _ in xbmcplugin.ITEMS if 'FEmy_videos' in u]


def your_videos_pages(monkeypatch, uploads, named=True, playlist=()):
    """Pages by id for Your videos: My videos empty, the Playlists page naming the account's channel through Watch
    later (unless not `named`), that channel's page with a Videos row of `uploads` (none: no such row), and its
    Uploads playlist with the videos in `playlist`."""
    def shelf(items, endpoint=None, continuation=None):
        return {'title': '', 'items': items, 'continuation': continuation, 'shorts': False, 'endpoint': endpoint}

    watch_later = parser._item_base('playlist', 'Watch later', '', {'type': 'browse', 'browse_id': 'VLWL'})
    watch_later.update(id='WL', channel_id='UCme' if named else '')
    channel_rows = [shelf([video('foryouxxxxx')])]
    if uploads:
        channel_rows.append(shelf([video(v) for v in uploads], {'type': 'browse', 'browse_id': 'UCme',
                                                                 'params': pages.VIDEOS_ROW_PARAMS + 'cAI'}, 'MORE'))
    by_id = {'FEmy_videos': {'header': None, 'tabs': [], 'continuation': None, 'shelves': [], 'message': 'Empty'},
             'FEplaylist_aggregation': {'header': None, 'tabs': [], 'continuation': None,
                                        'shelves': [shelf([watch_later])]},
             'UCme': {'header': None, 'tabs': [], 'continuation': None, 'shelves': channel_rows},
             'VLUUme': {'header': None, 'tabs': [], 'continuation': None,
                        'shelves': [shelf([video(v) for v in playlist])] if playlist else [], 'message': ''}}
    xbmcaddon.SETTINGS['pages_per_listing'] = 1
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: desc)
    monkeypatch.setattr(parser, 'parse_page', lambda desc: by_id[desc['id']])


def test_your_videos_lists_the_accounts_uploads_playlist_when_my_videos_is_empty(monkeypatch):
    """#1666: YouTube's TV client answers My videos with "Videos you upload to YouTube will appear here" even for
    an account with uploads; the own channel's Uploads playlist lists all of them, Shorts too (#1732), rather than
    its page's Videos row, which has only long videos."""
    your_videos_pages(monkeypatch, ['longxxxxxxx'], playlist=['shortxxxxxx', 'longxxxxxxx'])
    run('browse', '?id=FEmy_videos').dispatch()
    assert [u.split('v=')[1] for u, _, _ in xbmcplugin.ITEMS if '/play/' in u] == ['shortxxxxxx', 'longxxxxxxx']


def test_your_videos_lists_the_channels_videos_row_when_its_uploads_playlist_is_empty(monkeypatch):
    your_videos_pages(monkeypatch, ['upload1xxxx', 'upload2xxxx'])
    run('browse', '?id=FEmy_videos').dispatch()
    listed = [url for url, _, _ in xbmcplugin.ITEMS]
    assert [u.split('v=')[1] for u in listed if '/play/' in u] == ['upload1xxxx', 'upload2xxxx']
    assert 'ctoken=MORE' in listed[-1]  # pages on through the Videos row


def test_your_videos_keeps_youtubes_message_when_the_channel_has_no_uploads(monkeypatch):
    import xbmcgui
    your_videos_pages(monkeypatch, [])
    del xbmcgui.NOTIFICATIONS[:]
    run('browse', '?id=FEmy_videos').dispatch()
    assert not [u for u, _, _ in xbmcplugin.ITEMS if '/play/' in u]
    assert 'Empty' in str(xbmcgui.NOTIFICATIONS)


def test_your_videos_lists_the_uploads_playlist_when_the_channel_page_has_no_videos_row(monkeypatch):
    """#1666: a Brand Account's own channel page had no Videos row; its Uploads playlist (UU...) lists them."""
    your_videos_pages(monkeypatch, [], playlist=['upload1xxxx', 'upload2xxxx'])
    run('browse', '?id=FEmy_videos').dispatch()
    assert [u.split('v=')[1] for u, _, _ in xbmcplugin.ITEMS if '/play/' in u] == ['upload1xxxx', 'upload2xxxx']


def test_the_uploads_playlist_is_uu_and_the_channel_id_after_uc():
    assert router.uploads_playlist('UCLA_DiR1FfKNvjuUpBHmylQ') == 'VLUULA_DiR1FfKNvjuUpBHmylQ'


def brand_account(monkeypatch, handle, channel_id):
    """The account switcher's handle for the identity signed in, and the channel resolve_url gives for it."""
    asked = []
    monkeypatch.setattr(router.InnerTube, 'own_channel_handle', lambda self: handle)
    monkeypatch.setattr(router.InnerTube, 'resolve_channel', lambda self, h: asked.append(h) or channel_id)
    return asked


def test_with_a_brand_account_your_videos_finds_the_channel_by_its_handle(monkeypatch):
    """#1666: with a Brand Account, the Playlists page may name no channel; the account switcher names the
    identity's handle, which resolves to its channel."""
    your_videos_pages(monkeypatch, ['upload1xxxx'], named=False)
    asked = brand_account(monkeypatch, '@mine', 'UCme')
    run('browse', '?id=FEmy_videos').dispatch()
    assert asked == ['@mine']
    assert [u.split('v=')[1] for u, _, _ in xbmcplugin.ITEMS if '/play/' in u] == ['upload1xxxx']


def test_without_a_handle_your_videos_keeps_youtubes_message(monkeypatch):
    import xbmcgui
    your_videos_pages(monkeypatch, ['upload1xxxx'], named=False)
    asked = brand_account(monkeypatch, None, 'UCme')
    del xbmcgui.NOTIFICATIONS[:]
    run('browse', '?id=FEmy_videos').dispatch()
    assert asked == [] and not [u for u, _, _ in xbmcplugin.ITEMS if '/play/' in u]
    assert 'Empty' in str(xbmcgui.NOTIFICATIONS)


def _playlist(playlist_id, channel_id):
    return {'kind': 'playlist', 'title': playlist_id, 'thumb': '', 'channel_id': channel_id,
            'target': {'type': 'browse', 'browse_id': 'VL' + playlist_id}}


def test_librarys_playlists_row_opens_the_whole_playlists_page():
    """#1735: YouTube gives Library's Playlists row no page of its own, so it listed only its few playlists, without
    the Owned and Saved folders the playlists_page setting puts on the account's Playlists page."""
    row = {'title': 'Playlists', 'items': [_playlist('PLa', 'UCme'), _playlist('LL', 'UCme')], 'endpoint': None,
           'continuation': None, 'shorts': False}
    assert router._shelf_page({'ep': 'browse', 'id': 'FElibrary'}, row) == (router.PLAYLISTS_PAGE, None)
    assert router._shelf_page({'ep': 'browse', 'id': 'UCother'}, row) is None  # a channel's Playlists row
    assert router._shelf_page({'ep': 'browse', 'id': 'FElibrary', 'ctoken': 'x'}, row) is None


def test_the_channel_menu_setting_leaves_entries_out_of_channels_menus_only(monkeypatch):
    """#1738: as menu_hidden does for videos' menus."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.CHANNEL_MENU_SETTING, 'local_feeds|favourite|nonsense')
    hidden = router.hidden_channel_menu_entries()
    assert hidden == {'local_feeds', 'favourite'}
    channel = {'kind': 'channel', 'title': 'C', 'thumb': '', 'channel': '',
               'target': {'type': 'browse', 'browse_id': 'UCc'}}
    labels = [label for label, _ in router._folder_menu(channel, set(), set(), favourite_keys=set(), hidden=hidden)]
    assert labels == ['str30106', 'str30266', 'str30290']
    playlist = dict(_playlist('PLa', 'UCme'), channel='Me')
    labels = [label for label, _ in router._folder_menu(playlist, favourite_keys=set(), hidden=hidden)]
    assert 'str30376' in labels  # a playlist keeps Add to favourites


def test_every_channel_menu_entry_has_a_setting_option():
    import os
    import xml.etree.ElementTree as ET
    path = os.path.join(os.path.dirname(router.__file__), '..', '..', 'settings.xml')
    setting = next(s for s in ET.parse(path).getroot().iter('setting') if s.get('id') == router.CHANNEL_MENU_SETTING)
    assert tuple(o.text for o in setting.iter('option')) == router.CHANNEL_MENU_ENTRIES


def test_the_main_menu_ends_with_settings_unless_left_out(monkeypatch):
    """#1739: Settings was only in the TV interface's rail and Kodi's add-on information."""
    monkeypatch.setattr(router.Plugin, 'menu_entries', lambda self: ([], []))
    xbmcaddon.SETTINGS.update(show_tv_interface=False, show_accounts=False, show_settings=True)
    run('').dispatch()
    assert [url for url, _, _ in xbmcplugin.ITEMS] == [router.url_for('settings')]
    xbmcaddon.SETTINGS['show_settings'] = False
    xbmcplugin.reset()
    run('').dispatch()
    assert xbmcplugin.ITEMS == []
    opened = []
    monkeypatch.setattr(router.kodi.ADDON, 'openSettings', lambda: opened.append(True), raising=False)
    run('settings').dispatch()
    assert opened == [True]


def test_saved_playlists_offer_remove_from_library_and_own_ones_dont():
    """Watch later and Liked videos are the account's, so their channel is: a playlist from another channel is a
    saved one. Without them in the listing, nothing is offered."""
    items = [_playlist('WL', 'UCme'), _playlist('PLmine', 'UCme'), _playlist('PLsaved', 'UCother')]
    own = router.own_channel(items)
    assert own == 'UCme'
    labels = [[label for label, _ in router._folder_menu(item, own_channel=own)] for item in items]
    assert ['str30334' in menu for menu in labels] == [False, False, True]
    assert router.own_channel(items[1:]) is None


def _playlists_page(monkeypatch):
    """The account's Playlists page: Watch later, one of its own, one saved from another channel, and a Mix."""
    items = []
    for playlist_id, channel_id in (('WL', 'UCme'), ('PLmine', 'UCme'), ('PLsaved', 'UCother'), ('RDmix', '')):
        item = parser._item_base('playlist', playlist_id, '', {'type': 'browse', 'browse_id': 'VL' + playlist_id})
        item.update(id=playlist_id, channel_id=channel_id)
        items.append(item)
    page = {'header': None, 'tabs': [], 'continuation': None, 'shelves': [
        {'title': '', 'items': items, 'continuation': None, 'shorts': False, 'endpoint': None}]}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: page)


def _listed(query):
    del xbmcplugin.ITEMS[:]
    run('browse', query).dispatch()
    return [li.getLabel() for _, li, _ in xbmcplugin.ITEMS]


@pytest.mark.parametrize('mode, expected', [
    (0, ['WL', 'PLmine', 'PLsaved', 'RDmix']),
    (1, ['str30341 (2)', 'str30342 (2)', 'WL', 'PLmine', 'PLsaved', 'RDmix']),
    (2, ['str30341 (2)', 'str30342 (2)']),
])
def test_playlists_page_adds_owned_and_saved_folders_as_set(monkeypatch, mode, expected):
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'playlists_page', mode)
    _playlists_page(monkeypatch)
    assert _listed('?id=FEplaylist_aggregation') == expected


def test_owned_and_saved_folders_list_their_half(monkeypatch):
    """Owned holds the account's playlists, Watch later and Liked videos among them; Saved the others (a Mix too),
    which keep their Remove from library."""
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'playlists_page', 1)
    _playlists_page(monkeypatch)
    _listed('?id=FEplaylist_aggregation')
    owned, saved = (urllib.parse.urlsplit(url).query for url, _, _ in xbmcplugin.ITEMS[:2])
    assert _listed('?' + owned) == ['WL', 'PLmine']
    assert _listed('?' + saved) == ['PLsaved', 'RDmix']
    _, li, _ = xbmcplugin.ITEMS[0]
    assert any(label == 'str30334' for label, _ in li.context_menu)


def test_other_playlist_listings_get_no_owned_and_saved_folders(monkeypatch):
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'playlists_page', 2)
    _playlists_page(monkeypatch)
    assert _listed('?id=FElibrary') == ['WL', 'PLmine', 'PLsaved', 'RDmix']


def test_remove_from_library_asks_youtube_and_refreshes(monkeypatch):
    calls = []
    monkeypatch.setattr(router.InnerTube, 'remove_saved_playlist', lambda self, playlist_id: calls.append(playlist_id))
    monkeypatch.setattr(xbmc, 'executebuiltin', calls.append)
    run('playlist/unsave', '?list=PLsaved').dispatch()
    assert calls == ['PLsaved', 'Container.Refresh']
