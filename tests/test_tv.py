import os
import re

import pytest
import xbmcaddon
import xbmcgui

from resources.lib.youtube import parser
from resources.lib.youtube.tv import items, model, skin


@pytest.fixture(autouse=True)
def rail_shown(monkeypatch):
    """Kodi reports the rail holding its entries, as it does unless the skin was reloaded (see
    TVWindow._skin_reloaded)."""
    import xbmc
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container(100).NumItems', '3')
    real = xbmc.getCondVisibility
    monkeypatch.setattr(xbmc, 'getCondVisibility', lambda c: c == 'Window.IsActive(youtube-tv.xml)' or real(c))


def video(video_id, short=False, watched=0):
    item = parser._item_base('video', 'Video ' + video_id, 'https://i.ytimg.com/%s.jpg' % video_id,
                             {'type': 'video', 'video_id': video_id})
    item.update(id=video_id, short=short, watched_pct=watched, duration=100)
    return item


def shelf(title, ids, token=None):
    return {'title': title, 'items': [video(i) for i in ids], 'continuation': token, 'shorts': False,
            'endpoint': None}


def page(shelves, token=None, tabs=None):
    return {'header': None, 'tabs': tabs or [], 'shelves': shelves, 'continuation': token, 'message': ''}


def loader(pages_by_token):
    calls = []

    def load(desc):
        calls.append(desc.get('ctoken'))
        return pages_by_token[desc.get('ctoken')]
    load.calls = calls
    return load


def test_shelves_become_rows_and_more_load_near_the_end():
    load = loader({
        None: page([shelf('Trending', 'ab', 'T1'), shelf('Music', 'cd')], token='P2'),
        'P2': page([shelf('Music', 'cd'), shelf('Gaming', 'ef')], token=None),
        'T1': page([shelf('', 'bg', 'T2')]),
    })
    screen = model.Screen({'ep': 'browse', 'id': 'FEtopics'}, 'Home', load).open()
    assert [r.title for r in screen.rows] == ['Trending', 'Music']
    screen.ensure(0)
    assert [r.title for r in screen.rows] == ['Trending', 'Music', 'Gaming']  # repeated Music left out
    assert not screen.can_grow()
    fresh = screen.more_items(screen.rows[0])
    assert [i['id'] for i in fresh] == ['g']  # b was already in the row
    assert screen.rows[0].token == 'T2'


def test_single_list_is_cut_into_rows_and_keeps_filling():
    load = loader({
        None: page([shelf('', 'abcdef', 'G2')]),
        'G2': page([shelf('', 'fghij')]),
    })
    screen = model.Screen({'ep': 'browse', 'id': 'UCuploads'}, 'Uploads', load).open()
    assert [len(r.items) for r in screen.rows] == [4, 2]
    first = screen.rows[0]
    first.pos = 3
    screen.ensure(0)
    assert [[i['id'] for i in r.items] for r in screen.rows] == [list('abcd'), list('efgh'), list('ij')]
    assert screen.rows[0] is first and first.pos == 3  # full rows keep their state
    assert all(r.grid for r in screen.rows)


def test_a_list_whose_next_page_only_repeats_it_stops_loading():
    load = loader({None: page([shelf('', 'abcdef', 'G2')]), 'G2': page([shelf('', 'abcdef', 'G3')])})
    screen = model.Screen({'ep': 'browse', 'id': 'FEplaylist_aggregation'}, 'Playlists', load).open()
    screen.ensure(0)
    assert load.calls == [None, 'G2'] and not screen.can_grow()


def test_a_row_whose_next_page_only_repeats_it_stops_loading():
    load = loader({'R2': page([shelf('', 'ab', 'R3')])})
    row = model.Row('Playlists', [video(i) for i in 'ab'], token='R2')
    screen = model.Screen({'ep': 'browse', 'id': 'FElibrary'}, 'Library', load)
    assert screen.more_items(row) == [] and row.token is None


def test_subscriptions_rows_are_new_uploads_then_most_relevant_then_shorts():
    shorts = shelf('Shorts', ['s'])
    shorts['shorts'] = True
    load = loader({
        None: page([shelf('Most relevant', 'rq'), shelf('', 'abc'), shorts, shelf('', 'd')], token='P2'),
        'P2': page([shelf('', 'ef')], token=None),
    })
    screen = model.Screen({'ep': 'browse', 'id': 'FEsubscriptions'}, 'Subscriptions', load,
                          feed_title='New uploads').open()
    assert [r.title for r in screen.rows] == ['New uploads', 'Most relevant', 'Shorts']
    assert [i['id'] for i in screen.rows[0].items] == list('abcd')
    assert not screen.can_grow()  # the feed grows to the right, not with more rows
    assert [i['id'] for i in screen.more_items(screen.rows[0])] == ['e', 'f']
    assert screen.rows[0].token is None


def test_tabs_row_and_filter():
    tabs = [{'kind': 'channel', 'title': t, 'selected': t == 'All', 'target': {'type': 'browse'},
             'thumb': 'https://yt3.example/%s.jpg' % t} for t in ('All', 'Grian', 'LTT')]
    load = loader({None: page([{'title': 'Today', 'items': [video('a'), video('s', short=True)],
                                'continuation': None, 'shorts': False, 'endpoint': None}], tabs=tabs)})
    screen = model.Screen({'ep': 'browse'}, 'Subscriptions', load, keep=lambda i: not i['short'],
                          tabs_title='Channels').open()
    assert screen.rows[0].title == 'Channels'
    assert [t['title'] for t in screen.rows[0].items] == ['Grian', 'LTT']
    assert [i['id'] for i in screen.rows[1].items] == ['a']


def test_pick_fonts_by_size_and_weight():
    fonts = [('font13', 30, False, False), ('font12', 25, False, False), ('font27', 27, False, False),
             ('font52_title', 52, True, False), ('font45_title', 45, True, False), ('font32_title', 32, True, False),
             ('font20_title', 20, True, False), ('font23_narrow', 23, False, False),
             ('font_MainMenu', 60, True, True), ('Mono26', 26, False, False)]
    picked = skin.pick_fonts(fonts)
    assert picked['hero_title'] == 'font52_title'
    assert picked['row_title'] == 'font32_title'
    assert picked['hero_plot'] == 'font27'
    assert picked['tile_meta'] == 'font23_narrow'
    assert picked['badge'] == 'font20_title'
    assert skin.pick_fonts([])['rail'] == 'font13'


def test_pick_fonts_prefers_skin_named_fonts():
    fonts = [('font13', 30, False, False), ('font52_title', 52, True, False),
             ('youtube_hero_title', 50, True, False), ('YouTube_Rail', 30, False, False)]
    picked = skin.pick_fonts(fonts)
    assert picked['hero_title'] == 'youtube_hero_title'
    assert picked['rail'] == 'YouTube_Rail'
    assert picked['tile_title'] == 'font13'  # unnamed roles still guess, never from youtube_ fonts
    assert picked['badge'] == 'font13'


def test_read_fonts_keeps_skin_named_fonts(tmp_path):
    font_xml = tmp_path / 'Font.xml'
    font_xml.write_text('<fonts><fontset id="A"><font><name>youtube_badge</name><filename>NotoCJK-Light.ttf'
                        '</filename><size>20</size></font></fontset></fonts>')
    assert skin.read_fonts(str(font_xml), 'A', 1080) == [('youtube_badge', 20.0, False, False)]


def test_a_skins_default_resolution_comes_first():
    """Estuary lists 4:3 at 1440 lines first; its fonts are sized for its default, 16:9 at 1080."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring('<addon><extension><res height="1440" folder="xml"/><res height="1280" folder="xml"/>'
                         '<res height="1080" default="true" folder="xml"/></extension></addon>')
    assert [r.get('height') for r in skin.resolutions(root)] == ['1080', '1440', '1280']


def test_read_fonts_scales_and_skips(tmp_path):
    font_xml = tmp_path / 'Font.xml'
    font_xml.write_text('''<fonts><fontset id="Other"><font><name>x</name><filename>a.ttf</filename><size>9</size>
        </font></fontset><fontset id="Arial">
        <font><name>font13</name><filename>arial.ttf</filename><size>20</size></font>
        <font><name>big</name><filename>arial.ttf</filename><size>30</size><style>bold</style></font>
        <font><name>caps</name><filename>arial.ttf</filename><size>30</size><style>uppercase</style></font>
        <font><name>clock</name><filename>Roboto-Thin.ttf</filename><size>50</size></font>
        </fontset></fonts>''')
    fonts = skin.read_fonts(str(font_xml), 'Arial', 720)
    assert fonts == [('font13', 30.0, False, False), ('big', 45.0, True, False), ('caps', 45.0, False, True)]


def test_render_fills_template():
    template = ('<window><controls>@include:tile@<font>@font:rail@</font></controls>'
                '<include name="tile"><texture>@media@/white.png</texture></include></window>')
    xml = skin.render(template, {'rail': 'font30'}, 'C:\\addon\\media', '/icon.png')
    assert xml == '<window><controls><texture>C:/addon/media/white.png</texture><font>font30</font></controls></window>'


def test_render_takes_the_skins_youtube_colours_else_the_templates():
    template = '<c>@color:accent:FF3D8BFF@</c><c>@color:text:FFFFFFFF@</c>'
    assert skin.render(template, {}, '', '') == '<c>FF3D8BFF</c><c>FFFFFFFF</c>'
    assert skin.render(template, {}, '', '', colors={'youtube_accent': 'YouTube_Accent'}) == \
        '<c>YouTube_Accent</c><c>FFFFFFFF</c>'  # the skin's name as it wrote it: Kodi looks it up


def test_skin_colours_are_read_from_its_defaults(tmp_path, monkeypatch):
    (tmp_path / 'colors').mkdir()
    (tmp_path / 'colors' / 'defaults.xml').write_text(
        '<colors><color name="YouTube_Accent">FFE5A00D</color><color name="white">FFFFFFFF</color></colors>')
    monkeypatch.setattr(skin.xbmcvfs, 'translatePath', lambda path: str(tmp_path))
    assert skin.skin_colors() == {'youtube_accent': 'YouTube_Accent', 'white': 'white'}
    (tmp_path / 'colors' / 'defaults.xml').unlink()
    assert skin.skin_colors() == {}


def test_without_skin_colours_the_bundled_windows_keep_their_palette():
    for name in ('youtube-tv.xml', 'youtube-overlay.xml'):
        with open(os.path.join(os.path.dirname(skin.TEMPLATE), name), encoding='utf-8') as handle:
            xml = skin.render(handle.read(), {}, '/media', '/icon.png')
        assert '@' not in re.sub(r'<!--.*?-->', '', xml, flags=re.S)  # every placeholder filled


def test_video_tile_badges_and_meta(english):
    xbmcaddon.STRINGS.clear()
    english(30303, 30304, 30305)
    item = video('a', watched=40)
    item.update(channel='Blender', views=1234567, published='2 weeks ago', duration=635)
    li = items.video_tile(item, None, 80)
    assert li.label2 == 'Blender • 1.2M views • 2 weeks ago'
    assert li.getProperty('badge') == '10:35'
    assert li.getProperty('progress') == '40'
    assert items.short_count(51000) == '51K' and items.short_count(999) == '999'


def test_watched_percent():
    assert model.watched_percent(0, 600) == 0
    assert model.watched_percent(30, 0) == 0
    assert model.watched_percent(150, 600) == 25
    assert model.watched_percent(2, 600) == 1  # just started still shows a sliver
    assert model.watched_percent(595, 600) == 100  # stopped in the closing seconds
    assert model.watched_percent(150, 600, duration=610) == 25  # Kodi and YouTube round the length differently
    # An ended live stream still served as live HLS: Kodi's time is in a 2-hour window of a 3.5-hour video.
    assert model.watched_percent(7140, 7200, duration=12300) == 0


def test_find_video_on_every_row():
    load = loader({None: page([shelf('A', 'abc'), shelf('B', 'cd')])})
    screen = model.Screen({'ep': 'browse'}, 'Home', load).open()
    assert [(r.title, i) for r, i in screen.find_video('c')] == [('A', 2), ('B', 0)]


def test_local_screen_rebuilds_on_refresh():
    searches = ['cats']
    screen = model.LocalScreen('Search', lambda: [model.Row('Recent', [{'kind': 'query', 'title': q}
                                                                       for q in searches])]).open()
    assert [i['title'] for i in screen.rows[0].items] == ['cats']
    searches.insert(0, 'dogs')
    screen.refresh()
    assert [i['title'] for i in screen.rows[0].items] == ['dogs', 'cats']
    assert not screen.can_grow()


def test_short_clip_is_not_done_at_once():
    assert model.watched_percent(1, 8) == 12
    assert model.watched_percent(7.7, 8) == 100  # within 5% of the end


def test_ensure_gives_up_on_pages_that_stay_empty():
    pages_by_token = {None: page([shelf('', 'abcd', 'T0')])}
    for n in range(20):  # every later page is filtered out entirely
        pages_by_token['T%d' % n] = page([{'title': '', 'items': [video('s%d' % n, short=True)],
                                           'continuation': 'T%d' % (n + 1), 'shorts': False, 'endpoint': None}])
    load = loader(pages_by_token)
    screen = model.Screen({'ep': 'browse'}, 'Feed', load, keep=lambda i: not i['short']).open()
    screen.ensure(0)
    assert len(load.calls) == 1 + model.MAX_EMPTY_PAGES
    assert screen.can_grow()  # a later move may try again


def test_section_tabs_are_not_a_channel_row():
    tabs = [{'kind': 'folder', 'title': t, 'selected': t == 'Home',
             'target': {'type': 'browse', 'browse_id': 'UCx', 'params': t}, 'thumb': ''}
            for t in ('Home', 'Videos', 'Playlists')]
    load = loader({None: page([shelf('Uploads', 'ab'), shelf('Popular', 'cd')], tabs=tabs)})
    screen = model.Screen({'ep': 'browse', 'id': 'UCx'}, 'Channel', load, tabs_title='Channels').open()
    assert screen.rows[0].title == '' and not screen.rows[0].avatars
    assert [t['title'] for t in screen.rows[0].items] == ['Videos', 'Playlists']


def test_resume_label_handles_both_kodi_wordings(monkeypatch):
    import xbmc

    from resources.lib.youtube.tv import window
    assert window.resume_label('1:05') == 'Resume from 1:05'  # Kodi 19+: "Resume from {0:s}"
    monkeypatch.setitem(xbmc.LOCALIZED, 12022, 'Resume from %s')
    assert window.resume_label('1:05') == 'Resume from 1:05'


def test_video_tile_fanart_is_the_channel_banner_when_known():
    item = video('a')
    assert items.video_tile(item, None, 80).art['fanart'] == item['thumb']
    assert items.video_tile(item, None, 80, 'https://banner').art['fanart'] == 'https://banner'
    assert items.tile(item, None, 80, fanart='https://banner').art['fanart'] == 'https://banner'


class FakeBanners:
    def __init__(self, found):
        self.found = found  # channel id -> banner, '' when the channel has none
        self.known = {}

    def fetch_all(self, channel_ids):
        self.known.update((c, self.found[c]) for c in channel_ids if c in self.found)

    def unknown(self, channel_ids):
        return [c for c in channel_ids if c not in self.known]

    def get(self, channel_id):
        return self.known.get(channel_id, '')


def test_window_sets_banners_and_retries_channels_not_looked_up():
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    win.banners = FakeBanners({'UCa': 'https://banner-a', 'UCb': ''})
    tiles = {v: items.video_tile(video(v), None, 80) for v in ('1', '2', '3')}
    win._bannered.update(tiles)
    win._show_banners([('1', 'UCa', tiles['1']), ('2', 'UCb', tiles['2']), ('3', 'UCc', tiles['3'])])
    assert tiles['1'].art['fanart'] == 'https://banner-a'
    assert tiles['2'].art['fanart'] == video('2')['thumb']  # the channel has no banner
    assert win._bannered == {'1', '2'}  # UCc's lookup failed: tried again next time it is shown


def channel(channel_id):
    return parser._item_base('channel', 'Channel', 'https://yt3/avatar', {'type': 'browse', 'browse_id': channel_id})


def test_channel_tile_fanart_is_its_banner_when_known():
    assert items.tile(channel('UCa'), None, 80, True).art['fanart'] == 'https://yt3/avatar'
    assert items.tile(channel('UCa'), None, 80, True, 'https://banner').art['fanart'] == 'https://banner'


def test_window_puts_channel_banners_behind_channel_tiles():
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    assert win._banner_channel(channel('UCa'), None) == 'UCa'
    assert win._banner_channel(dict(video('1'), channel_id='UCb'), None) == 'UCb'
    assert win._banner_channel(channel('FEtopics'), None) == ''
    tab = dict(channel('FEsubscriptions'), kind='tab', channel_id='UCc')
    assert win._banner_channel(tab, None) == 'UCc'  # a Subscriptions tab
    win.banners = FakeBanners({'UCa': 'https://banner-a'})
    tile = items.tile(channel('UCa'), None, 80, True)
    win._bannered.add('UCa')
    win._show_banners([('UCa', 'UCa', tile)])
    assert tile.art['fanart'] == 'https://banner-a'


def test_window_looks_up_banners_of_shown_videos_with_a_known_channel(monkeypatch):
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    shown = [('1', 'UCa', 'tile1'), ('2', '', 'tile2')]
    monkeypatch.setattr(win, '_shown_tiles', lambda: iter(shown))
    started = []
    monkeypatch.setattr(window.threading, 'Thread',
                        lambda target, args, name: type('T', (), {'start': lambda s: started.append(args)})())
    win._banners_soon()
    win._banners_soon()  # already on its way: not asked for again
    assert started == [([('1', 'UCa', 'tile1')],)]


class FakeList:
    """Like Kodi's list control: adding items binds the whole list again and selects its first item."""

    def __init__(self, size, selected):
        self.size, self.selected = size, selected

    def getSelectedPosition(self):  # noqa: N802 (Kodi API)
        return self.selected

    def addItems(self, new):  # noqa: N802
        self.size += len(new)
        self.selected = 0

    def selectItem(self, position):  # noqa: N802
        self.selected = position


def test_window_keeps_the_focused_tile_when_a_row_loads_more(monkeypatch):
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    row = model.Row('Row', [video(str(i)) for i in range(10)], 'more')
    row.listitems = list(row.items)
    control = FakeList(10, 8)
    win.stack = [type('S', (), {'more_items': lambda self, r: [video('10'), video('11')]})()]
    monkeypatch.setattr(win, '_row', lambda slot: row)
    monkeypatch.setattr(win, 'getControl', lambda control_id: control, raising=False)
    monkeypatch.setattr(win, '_tile', lambda r, item: item)
    monkeypatch.setattr(win, '_describe_soon', lambda: None)
    monkeypatch.setattr(win, '_banners_soon', lambda: None)
    win._more_items()
    assert (control.size, control.selected) == (12, 8)


def test_row_stops_at_its_last_tile():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png')
    row = ET.fromstring(xml).find(".//control[@id='200']")
    assert row.findtext('onright') == 'noop'  # Kodi wraps a list round to its first tile without one


def test_window_draws_playback_under_its_background():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png')
    first, second = ET.fromstring(xml).find('controls')[:2]
    # Kodi only presents video through a videowindow outside fullscreen: without one, playback stalls
    assert first.get('type') == 'videowindow' and first.findtext('visible') == 'Player.HasVideo'
    assert second.get('type') == 'image'


def test_window_plays_videos_on_watch_later_flagged_for_removal(monkeypatch):
    import xbmc

    from resources.lib.youtube import router
    from resources.lib.youtube.tv import window

    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    win = window.TVWindow()
    win.stack = [model.Screen({'ep': 'browse', 'id': 'VLWL'}, 'Watch later', lambda desc: page([]))]
    win._play(video('aaaaaaaaaaa'))
    win.stack = [model.Screen({'ep': 'browse', 'id': 'FEsubscriptions'}, 'Subscriptions', lambda desc: page([]))]
    win._play(video('bbbbbbbbbbb'))
    win._play(dict(video('ccccccccccc'), playlist_entry={'playlist_id': 'WL', 'set_video_id': 'ABC'}))
    assert builtins == ['PlayMedia(%s,noresume)' % router.url_for('play', v='aaaaaaaaaaa', wl=1),
                        'PlayMedia(%s,noresume)' % router.url_for('play', v='bbbbbbbbbbb'),
                        'PlayMedia(%s,noresume)' % router.url_for('play', v='ccccccccccc', wl=1)]


def test_window_asks_once_where_to_start_a_part_watched_video(monkeypatch):
    """The window asks Resume or Play from beginning itself; PlayMedia would ask again (Kodi keeps a resume point
    for every plugin URL it plays, the start time included), so it's told not to."""
    import xbmc
    import xbmcgui

    from resources.lib.youtube import router
    from resources.lib.youtube.tv import window

    builtins, menus = [], []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    monkeypatch.setattr(xbmcgui.Dialog, 'contextmenu', lambda self, items: menus.append(items) or 0, raising=False)
    win = window.TVWindow()
    win.stack = [model.Screen({'ep': 'browse', 'id': 'FEsubscriptions'}, 'Subscriptions', lambda desc: page([]))]
    win._play(video('aaaaaaaaaaa', watched=40))
    assert len(menus) == 1
    assert builtins == ['PlayMedia(%s,noresume)' % router.url_for('play', v='aaaaaaaaaaa', t=40)]


def test_window_plays_a_live_stream_from_the_start_when_asked(monkeypatch):
    import xbmc

    from resources.lib.youtube import router
    from resources.lib.youtube.tv import window

    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    win = window.TVWindow()
    win.stack = [model.Screen({'ep': 'browse', 'id': 'FEsubscriptions'}, 'Subscriptions', lambda desc: page([]))]
    live = dict(video('aaaaaaaaaaa'), live=True)
    win._play(live)
    win._play(live, from_start=True)
    assert builtins == ['PlayMedia(%s,noresume)' % router.url_for('play', v='aaaaaaaaaaa'),
                        'PlayMedia(%s,noresume)' % router.url_for('play', v='aaaaaaaaaaa', from_start=1)]


def test_a_playlist_tiles_menu_plays_it_all_shuffled_or_one_at_random(monkeypatch):
    import xbmc
    import xbmcaddon

    from resources.lib.youtube import router
    from resources.lib.youtube.tv import window

    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_SHUFFLE, True)
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_PLAY_RANDOM, True)
    tile = {'kind': 'playlist', 'title': 'P', 'thumb': '', 'channel_id': '', 'id': 'PLx',
            'target': {'type': 'browse', 'browse_id': 'VLPLx'}}
    choices = window.TVWindow._playlist_play_choices(tile)
    assert [label for label, _ in choices] == ['str30126', 'str30414', 'str30415']
    for _, run in choices:
        run()
    assert builtins == ['RunPlugin(%s)' % router.url_for('play_playlist', list='PLx'),
                        'RunPlugin(%s)' % router.url_for('play_playlist', list='PLx', order='shuffle'),
                        'RunPlugin(%s)' % router.url_for('play_playlist', list='PLx', order='random')]


def test_window_lists_favourites_by_kind_and_keeps_and_removes_them(monkeypatch):
    from resources.lib.youtube import favourites, router
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    assert [row.items[0]['title'] for row in win._favourite_rows()] == ['str30379']  # none yet: how to add some
    refreshed = []
    monkeypatch.setattr(win, '_refresh_screen', lambda: refreshed.append(1))
    tile = dict(video('aaaaaaaaaaa'), channel='Chan')
    label, add = win._favourite_choice(router.favourite_of(tile))
    assert label == 'str30376'
    add()
    favourites.add({'kind': 'channel', 'id': 'UCc', 'title': 'Chan'})
    rows = win._favourite_rows()
    assert [(row.title, row.avatars, [i['kind'] for i in row.items]) for row in rows] == [
        ('str30134', True, ['channel']), ('str30383', False, ['video'])]
    label, remove = win._favourite_choice(router.favourite_of(tile))
    assert label == 'str30377'
    remove()
    assert ('video', 'aaaaaaaaaaa') not in favourites.kept_keys() and refreshed == [1]


def test_window_menus_know_a_videos_channel_from_its_tile_or_watch_page(monkeypatch):
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    assert win._menu_channel(dict(video('aaaaaaaaaaa'), channel_id='UCtile')) == 'UCtile'
    monkeypatch.setattr(win.descriptions, 'get', lambda video_id: {'c': 'UCwatch'})
    assert win._menu_channel(video('aaaaaaaaaaa')) == 'UCwatch'
    monkeypatch.setattr(win.descriptions, 'get', lambda video_id: None)
    assert win._menu_channel(video('aaaaaaaaaaa')) == ''  # Home's tiles: Go to channel looks it up when chosen


def test_window_go_to_channel_looks_the_channel_up_then_opens_it(monkeypatch):
    from resources.lib.youtube import describe
    from resources.lib.youtube.tv import window

    opened = []
    win = window.TVWindow()
    monkeypatch.setattr(win, '_open_browse', lambda browse_id, params, title: opened.append((browse_id, title)))
    monkeypatch.setattr(describe, 'video_channel', lambda video_id, store, fetch=None: 'UCchan')
    win._go_to_channel_of(dict(video('aaaaaaaaaaa'), channel='Chan'))
    assert opened == [('UCchan', 'Chan')]
    shown = []
    monkeypatch.setattr(describe, 'video_channel', lambda video_id, store, fetch=None: '')
    monkeypatch.setattr(xbmcgui.Dialog, 'notification', lambda self, *args, **kwargs: shown.append(args[1]))
    win._go_to_channel_of(video('aaaaaaaaaaa'))
    assert opened == [('UCchan', 'Chan')] and shown == ['str30366']


def test_window_offers_remove_from_watch_later_for_its_videos(monkeypatch):
    """Like any playlist: a Watch later tile, wherever it shows, is taken off in place."""
    from resources.lib.youtube import kodi
    from resources.lib.youtube.tv import window

    removed = []
    monkeypatch.setattr(window.TVWindow, '_remove_from_watch_later', lambda self, video_id: removed.append(video_id))
    win = window.TVWindow()

    def offered(page_id, item):
        win.stack = [model.Screen({'ep': 'browse', 'id': page_id}, '', lambda desc: page([]))]
        label, action = win._watch_later_choice(item, model.video_id_of(item))
        if label == kodi.string(30260):
            action()
        return label

    # On Watch later's own page, its tiles carry the WL playlist entry and play within WL.
    listed = video('aaaaaaaaaaa')
    listed['target']['playlist_id'] = 'WL'
    listed['playlist_entry'] = {'playlist_id': 'WL', 'set_video_id': 'ABC'}
    assert offered('VLWL', listed) == kodi.string(30260)
    # In the Library's Watch later row they only play within WL.
    in_row = video('bbbbbbbbbbb')
    in_row['target']['playlist_id'] = 'WL'
    assert offered('FElibrary', in_row) == kodi.string(30260)
    # Anywhere else a video is saved instead.
    assert offered('FElibrary', video('ccccccccccc')) == kodi.string(30259)
    assert removed == ['aaaaaaaaaaa', 'bbbbbbbbbbb']


@pytest.mark.parametrize('target, item_id, label', [
    ({'type': 'video', 'video_id': 'abcdefghijk', 'playlist_id': 'RDabcdefghijk'}, None, 'Mix'),
    ({'type': 'browse', 'browse_id': 'VLRDabcdefghijk'}, None, 'Mix'),
    ({'type': 'video', 'video_id': 'abcdefghijk'}, 'RDabcdefghijk', 'Mix'),
    ({'type': 'browse', 'browse_id': 'VLPLabc'}, 'PLabc', 'Playlist'),
    ({'type': 'video', 'video_id': 'abcdefghijk', 'playlist_id': 'PLabc'}, None, 'Playlist'),
])
def test_a_mix_tile_says_mix(english, monkeypatch, target, item_id, label):
    english(30169, 30306)
    badges = {}
    monkeypatch.setattr(xbmcgui.ListItem, 'setProperty', lambda self, key, value: badges.__setitem__(key, value))
    tile = parser._item_base('playlist', 'A list', '', target)
    tile['id'] = item_id
    items.folder_tile(tile)
    assert badges['badge'] == label


class _Rail:
    """Kodi's rail list: what is in it and which entry is selected."""

    def __init__(self):
        self.items = []
        self.selected = 0

    def reset(self):
        self.items = []

    def addItem(self, item):  # noqa: N802
        self.items.append(item)

    def selectItem(self, position):  # noqa: N802
        self.selected = position

    def getSelectedPosition(self):  # noqa: N802
        return self.selected


def _rail_window(monkeypatch, focus=200):
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    rail = _Rail()
    win.entries = [{'id': i, 'title': title, 'target': {'type': 'browse', 'browse_id': i}, 'thumb': ''}
                   for i, title in (('FEwhat_to_watch', 'Home'), ('FEsubscriptions', 'Subs'))]
    win.current_entry = 'FEsubscriptions'
    monkeypatch.setattr(win, 'getControl', lambda control_id: rail, raising=False)
    monkeypatch.setattr(win, 'getFocusId', lambda: focus, raising=False)
    return win, rail


def _plays(monkeypatch, playing):
    import xbmc

    monkeypatch.setattr(xbmc.Player, 'PLAYING', playing)


YOUTUBE_FILE = 'http://127.0.0.1:61152/mpd/aaaaaaaaaaa.mpd'


def test_rail_starts_with_now_playing_only_while_a_video_of_the_add_on_plays(monkeypatch):
    win, rail = _rail_window(monkeypatch)
    win._fill_rail()
    assert [i.label for i in rail.items] == ['Home', 'Subs']
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()
    assert [i.label for i in rail.items] == ['str30308', 'Home', 'Subs']
    assert rail.items[0].getProperty('wave') == '1' and not rail.items[1].getProperty('wave')
    _plays(monkeypatch, 'smb://nas/film.mkv')  # something that isn't the add-on's
    win._show_now_playing()
    assert [i.label for i in rail.items] == ['Home', 'Subs']


def test_rail_now_playing_counts_a_video_played_as_audio_only(monkeypatch):
    import xbmc

    win, rail = _rail_window(monkeypatch)
    _plays(monkeypatch, YOUTUBE_FILE)
    monkeypatch.setattr(xbmc.Player, 'AUDIO_ONLY', True)
    win._show_now_playing()
    assert rail.items[0].label == 'str30308'


def test_rail_now_playing_follows_the_player_events(monkeypatch):
    win, rail = _rail_window(monkeypatch)
    _plays(monkeypatch, YOUTUBE_FILE)
    win.watcher.onAVStarted()
    assert rail.items[0].label == 'str30308'
    _plays(monkeypatch, '')
    win.watcher.onPlayBackStopped()
    assert [i.label for i in rail.items] == ['Home', 'Subs']


def test_rail_now_playing_waits_for_the_window_when_it_is_not_on_screen(monkeypatch):
    win, rail = _rail_window(monkeypatch)

    def gone(control_id):
        raise RuntimeError('Non-Existent Control')
    monkeypatch.setattr(win, 'getControl', gone, raising=False)
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()  # full screen video: the window is not shown, the callback must not fail
    monkeypatch.setattr(win, 'getControl', lambda control_id: rail, raising=False)
    win._fill_rail()  # it is built again when the viewer comes back
    assert rail.items[0].label == 'str30308'


def test_rail_keeps_the_viewers_place_when_the_entry_comes_and_goes(monkeypatch):
    win, rail = _rail_window(monkeypatch, focus=100)
    win._fill_rail()
    rail.selected = 0  # the viewer is on Home, though Subs is the page shown
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()
    assert rail.items[rail.selected].label == 'Home'
    _plays(monkeypatch, '')
    win._show_now_playing()
    assert rail.items[rail.selected].label == 'Home'


def test_rail_opens_on_the_page_shown_when_the_viewer_is_on_the_rows(monkeypatch):
    win, rail = _rail_window(monkeypatch, focus=200)
    win._fill_rail()
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()
    assert rail.items[rail.selected].label == 'Subs'  # the page shown, now one place further down


def test_rail_click_on_now_playing_brings_the_video_to_the_front(monkeypatch):
    import xbmc

    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    win, rail = _rail_window(monkeypatch)
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()
    rail.selected = 0
    win.onClick(100)
    monkeypatch.setattr(xbmc.Player, 'AUDIO_ONLY', True)
    win.onClick(100)
    assert builtins == ['ActivateWindow(fullscreenvideo)', 'ActivateWindow(visualisation)']


def test_rail_click_still_opens_the_entry_under_the_cursor_with_now_playing_first(monkeypatch):
    win, rail = _rail_window(monkeypatch)
    opened = []
    monkeypatch.setattr(win, '_open_entry', lambda entry: opened.append(entry['id']))
    _plays(monkeypatch, YOUTUBE_FILE)
    win._show_now_playing()
    rail.selected = 2  # Subs, now third
    win.onClick(100)
    assert opened == ['FEsubscriptions']


def test_rail_now_playing_is_drawn_as_moving_bars():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png')
    root = ET.fromstring(xml)  # both layouts of the rail carry the bars through the shared snippet
    layouts = [root.find(".//control[@id='100']/itemlayout"), root.find(".//control[@id='100']/focusedlayout")]
    for layout in layouts:
        wave = 'String.IsEqual(ListItem.Property(wave),1)'
        group = next(g for g in layout.iter('control') if g.findtext('visible') == wave)
        bars = group.findall('control')
        assert len(bars) >= 3
        for bar in bars:
            animation = bar.find('animation')
            assert animation.get('effect') == 'zoom' and animation.get('pulse') == 'true'
            assert animation.text == 'Conditional'
    assert len({bar.find('animation').get('time') for bar in bars}) > 1  # out of step, so they look like sound


def test_rail_item_of_now_playing_has_no_picture():
    li = items.rail_item(items.now_playing_entry())
    assert li.getProperty('wave') == '1' and not li.art


def test_rail_scrolls_the_label_of_the_focused_entry_when_it_does_not_fit():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png')
    layout = ET.fromstring(xml).find(".//control[@id='100']/focusedlayout")
    label = next(c for c in layout.iter('control') if c.get('type') == 'label')
    assert label.findtext('scroll') == 'true'  # "Now playing" and long channel names are wider than the rail


def test_only_labels_of_a_focused_list_scroll():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        root = ET.fromstring(skin.render(f.read(), {}, '/media', '/icon.png'))
    scrolling = [c for c in root.iter('control') if c.findtext('scroll') == 'true']
    assert scrolling and all(c.findtext('visible', '').startswith('Control.HasFocus(') for c in scrolling)


def test_every_label_says_whether_it_scrolls():
    """A skin's defaults can make labels scroll, and Kodi applies them to this window too: a label that says
    nothing would scroll on every tile at once."""
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        root = ET.fromstring(skin.render(f.read(), {}, '/media', '/icon.png'))
    labels = [c for c in root.iter('control') if c.get('type') == 'label']
    assert labels and all(c.findtext('scroll') in ('true', 'false') for c in labels)


def test_the_focused_tiles_details_scroll_only_with_the_row_focused():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        root = ET.fromstring(skin.render(f.read(), {}, '/media', '/icon.png'))
    focused = root.find(".//control[@id='200']/focusedlayout")
    details = [c for c in focused.iter('control') if c.findtext('label') == '$INFO[ListItem.Label2]']
    assert sorted((c.findtext('visible'), c.findtext('scroll')) for c in details) == [
        ('!Control.HasFocus(200)', 'false'), ('Control.HasFocus(200)', 'true')]
    for layout in root.findall(".//control[@id='200']/itemlayout") + root.findall(".//control[@id='201']/*"):
        assert [c.findtext('scroll') for c in layout.iter('control')
                if c.findtext('label') == '$INFO[ListItem.Label2]'] in (['false'], [])


def test_description_scrolls_after_a_pause_while_the_row_has_focus():
    import os
    import xml.etree.ElementTree as ET

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        root = ET.fromstring(skin.render(f.read(), {}, '/media', '/icon.png'))
    autoscroll = root.find(".//control[@type='textbox']/autoscroll")
    assert autoscroll.get('delay') == '5000'
    assert autoscroll.text == 'Control.HasFocus(200) + !String.IsEmpty(Window.Property(plot.scroll))'


def test_a_move_in_the_row_restarts_the_description_pause(monkeypatch):
    from resources.lib.youtube.tv import window

    win, _ = _rail_window(monkeypatch)
    monkeypatch.setattr(win, '_more_items', lambda: None)
    win.setProperty(window.PLOT_SCROLL, '1')
    win.onAction(xbmcgui.Action(window.ACTION_RIGHT))
    assert win.getProperty(window.PLOT_SCROLL) == ''  # off at once, so Kodi restarts the pause
    win._plot_timer.join(1)
    assert win.getProperty(window.PLOT_SCROLL) == '1'


@pytest.mark.parametrize('shown', [True, False])
def test_rail_lists_accounts_only_when_the_setting_shows_them(monkeypatch, shown):
    """"Show Accounts in the main menu" covers the TV interface's rail too."""
    win, rail = _rail_window(monkeypatch)
    xbmcaddon.SETTINGS['show_accounts'] = shown
    monkeypatch.setattr(win.pages, 'menu_entries', lambda: ([], []))
    win._load_rail()
    assert [e['id'] for e in win.entries] == (['accounts', 'settings'] if shown else ['settings'])


@pytest.mark.parametrize('columns', skin.COLUMNS)
def test_rows_show_the_chosen_number_of_tiles(columns):
    import os
    import re
    import xml.etree.ElementTree as ET

    g = skin.geometry(columns)
    shown = skin.ROW_RIGHT - skin.ROW_LEFT - skin.PAD
    assert columns * g['slot_w'] <= shown - skin.PEEK and (columns + 1) * g['slot_w'] > shown
    assert g['w'] * 9 == g['h'] * 16  # pictures stay 16:9
    # the focused tile, grown, stays clear of its row's title and of the next row's
    assert g['row0_list'] + g['frame_top'] - (g['h'] / 2 + skin.FRAME) * (skin.FOCUS_ZOOM - 1) > g['row0_title'] + 48
    assert g['row0_list'] + g['meta_focused'] + 32 < g['row1_title']
    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png', g)
    assert not re.search(r'@g:\w+@', xml)
    row = ET.fromstring(xml).find(".//control[@id='200']")
    assert row.find('itemlayout').get('width') == str(g['slot_w'])


def test_an_unknown_tile_count_falls_back_to_four():
    assert skin.geometry(9) == skin.geometry(4)


def test_window_is_laid_out_again_when_the_tile_count_changes_while_open(monkeypatch):
    from resources.lib.youtube.tv import window

    monkeypatch.setattr(skin, 'columns_setting', lambda: 5)
    win = window.TVWindow()
    win.columns = 3
    screen = model.Screen({'ep': 'browse'}, 'Home', lambda *args: ([], None))
    win.stack, win.top, win.entries = [screen], 0, [{'id': 'home'}]
    closed = []
    monkeypatch.setattr(win, 'close', lambda: closed.append(True), raising=False)
    monkeypatch.setattr(win, 'getFocusId', lambda: 100, raising=False)
    win.onInit()
    assert closed and win.handover['stack'] == [screen] and win.handover['entries'] == [{'id': 'home'}]
    assert win.handover['_focus'] == 100
    again = window.TVWindow()
    again.adopt(win.handover)
    assert again.stack == [screen] and again.handover is None


def test_window_stays_when_the_tile_count_is_unchanged(monkeypatch):
    from resources.lib.youtube.tv import window

    monkeypatch.setattr(skin, 'columns_setting', lambda: 4)
    win = window.TVWindow()
    win.columns = 4
    monkeypatch.setattr(win, '_lay_out_again', lambda: pytest.fail('laid out again'))
    monkeypatch.setattr(win, '_guarded', lambda *a: None)
    monkeypatch.setattr(win, '_restart_plot_scroll', lambda: None)
    monkeypatch.setattr(win, '_show_now_playing', lambda: None)
    win.onInit()
    assert win.handover is None


def test_tile_count_is_read_afresh_after_the_settings_dialog(monkeypatch):
    from resources.lib.youtube import kodi
    from resources.lib.youtube.tv import window

    seen = {'value': 4}  # what the window's Addon object answers until it is made again
    monkeypatch.setattr(kodi, 'refresh', lambda: seen.update(value=3))
    monkeypatch.setattr(kodi, 'setting_int', lambda key: seen['value'] if key == 'tv_columns' else 0)
    win = window.TVWindow()
    win.columns = 4
    relaid = []
    monkeypatch.setattr(win, '_lay_out_again', lambda: relaid.append(True))
    monkeypatch.setattr(win, '_load_rail', lambda: None)
    monkeypatch.setattr(win, '_rebuild_screen', lambda: None)
    win._settings_changed()
    assert relaid


@pytest.mark.parametrize('had_focus, gets_focus', [(200, 200), (100, 100)])
def test_a_window_laid_out_again_gives_focus_back(monkeypatch, had_focus, gets_focus):
    from resources.lib.youtube.tv import window

    monkeypatch.setattr(skin, 'columns_setting', lambda: 4)
    screen = model.Screen({'ep': 'browse'}, 'Home', lambda *args: ([], None))
    screen.rows = [model.Row('Row', [object()])]
    win = window.TVWindow()
    win.columns = 4
    win.adopt({'stack': [screen], 'top': 0, 'entries': [{'id': 'home'}], '_focus': had_focus})
    focused = []
    for name in ('_fill_rail', '_show_rows', '_restart_plot_scroll', '_show_now_playing'):
        monkeypatch.setattr(win, name, lambda: None)
    monkeypatch.setattr(win, 'setFocusId', focused.append, raising=False)
    win.onInit()
    assert focused == [gets_focus] and win._focus is None


class Waits:
    """A monitor whose waits pass without Kodi shutting down; `during` runs while one waits."""

    def __init__(self, during=None):
        self.during = during

    def waitForAbort(self, timeout=0):  # noqa: N802 (Kodi API)
        if self.during:
            self.during()
        return False


@pytest.fixture
def history_window(monkeypatch):
    """A TV window showing a page by its browse id, signed in with Watch history on; returns (make, reloads)."""
    import xbmc

    from resources.lib.youtube import auth, kodi
    from resources.lib.youtube.tv import window

    monkeypatch.setattr(auth, 'active_account', lambda: ('account', {'name': 'Me'}))
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'report_history', True)
    monkeypatch.setattr(xbmc.Player, 'PLAYING', '')
    reloads = []
    monkeypatch.setattr(kodi.Cache, 'prune', staticmethod(lambda max_age=86400: reloads.append('pruned')))

    def make(page_id):
        win = window.TVWindow()
        win.stack = [type('Page', (), {'desc': {'ep': 'browse', 'id': page_id}})()]
        win._rebuild_screen = lambda: reloads.append('rebuilt')
        return win
    return make, reloads


def test_history_is_fetched_again_after_a_video(history_window):
    make, reloads = history_window
    for page_id in ('FElibrary', 'FEhistory'):
        make(page_id)._reload_history(Waits())
    assert reloads == ['pruned', 'rebuilt'] * 2


def test_other_pages_keep_their_cached_order(history_window, monkeypatch):
    make, reloads = history_window
    make('FEsubscriptions')._reload_history(Waits())
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'report_history', False)  # YouTube isn't told what was watched
    make('FEhistory')._reload_history(Waits())
    assert reloads == []


def test_history_isnt_fetched_once_the_viewer_moved_on(history_window, monkeypatch):
    import xbmc

    make, reloads = history_window
    win = make('FEhistory')
    win._reload_history(Waits(lambda: win.stack.append(type('Page', (), {'desc': {'id': 'FEwhat_to_watch'}})())))
    win = make('FEhistory')
    win._reload_history(Waits(lambda: monkeypatch.setattr(xbmc.Player, 'PLAYING', 'plugin://next')))
    assert reloads == []


def _reloaded_window(monkeypatch):
    """A window in use whose skin Kodi has reloaded: the rail was filled, yet Kodi reports it empty. Its controls
    are stale: any use of one fails the test."""
    import xbmc

    from resources.lib.youtube.tv import window
    win = window.TVWindow()
    win.rail_ids = ['FEwhat_to_watch', 'FEsubscriptions']
    win._rail_filled = True
    win.stack = [model.Screen({'id': 'FEwhat_to_watch'}, 'Home', lambda desc: None)]
    closed = []

    def stale(control_id):
        raise AssertionError('used control %d of a reloaded skin' % control_id)
    monkeypatch.setattr(win, 'getControl', stale, raising=False)
    monkeypatch.setattr(win, 'getFocusId', lambda: 200, raising=False)
    monkeypatch.setattr(win, 'close', lambda: closed.append(True), raising=False)
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container(100).NumItems', '0')
    return win, closed


def test_after_a_skin_reload_the_window_opens_again_without_touching_its_controls(monkeypatch):
    """#1689: Kodi builds the window's controls anew on a skin reload, but getControl hands back the old ones, and
    using them crashed Kodi (ControlList::getSelectedPosition)."""
    win, closed = _reloaded_window(monkeypatch)
    win.onInit()
    assert closed == [True]
    assert win.handover['stack'] == win.stack and win.handover['rail_ids'] == win.rail_ids


def test_a_click_or_action_after_a_skin_reload_opens_the_window_again(monkeypatch):
    for event in (lambda win: win.onClick(200), lambda win: win.onAction(xbmcgui.Action(7))):
        win, closed = _reloaded_window(monkeypatch)
        event(win)
        assert closed == [True]


def test_back_from_playback_the_window_is_not_opened_again(monkeypatch):
    from resources.lib.youtube.tv import window
    win = window.TVWindow()
    win.rail_ids, win._rail_filled = ['FEwhat_to_watch'], True
    assert not win._skin_reloaded()  # the fixture's Kodi reports the rail filled
    assert not window.TVWindow()._skin_reloaded()  # never filled: opening for the first time


def test_a_window_opened_again_doesnt_take_its_empty_lists_for_a_reload(monkeypatch):
    """The window opened after a reload takes rail_ids over, and Kodi reports its lists empty until it fills them:
    taking that for another reload closed and opened it again without end."""
    import xbmc

    from resources.lib.youtube.tv import window
    old, _ = _reloaded_window(monkeypatch)
    old.onInit()
    new = window.TVWindow()
    new.adopt(old.handover)
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container(100).NumItems', '0')
    assert not new._skin_reloaded()


@pytest.mark.parametrize('front', [True, False])
def test_an_empty_rail_is_a_skin_reload_only_while_the_window_is_in_front(monkeypatch, front):
    """#1793: the Home key leaves the rail's label empty too, as Kodi's home is in front by then."""
    import xbmc

    from resources.lib.youtube.tv import window
    win = window.TVWindow()
    win._rail_filled = True
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Container(100).NumItems', '')
    monkeypatch.setattr(xbmc, 'getCondVisibility', lambda c: front and c == 'Window.IsActive(youtube-tv.xml)')
    assert bool(win._skin_reloaded()) == front


@pytest.mark.parametrize('on', [True, False])
@pytest.mark.parametrize('stack,current,below', [
    (['home'], 'home', False),
    (['home', 'channel'], 'home', True),
    (['subs'], 'subs', True),
    ([], None, False),  # nothing opened yet
])
def test_the_home_key_goes_to_youtubes_home_first_when_the_setting_is_on(monkeypatch, on, stack, current, below):
    import xbmcaddon

    from resources.lib.youtube.tv import window
    monkeypatch.setitem(xbmcaddon.SETTINGS, window.HOME_SETTING, on)
    win, closed = window.TVWindow(), []
    win.entries = [{'id': 'search', 'target': {'type': 'search'}}, {'id': 'home', 'target': {'type': 'browse'}},
                   {'id': 'subs', 'target': {'type': 'browse'}}]
    win.stack, win.current_entry = stack, current
    monkeypatch.setattr(win, 'close', lambda: closed.append(True), raising=False)
    monkeypatch.setattr(win, 'getFocusId', lambda: 0, raising=False)
    win.onAction(xbmcgui.Action(122, window.KEY_HOME))
    assert bool(closed) == bool(win.handover) == (on and below)
    if closed:
        new = window.TVWindow()
        new.adopt(win.handover)
        assert new.stack == [] and new.current_entry is None  # it starts at YouTube's home


@pytest.mark.parametrize('on', [True, False])
@pytest.mark.parametrize('windows,home', [
    ([12005, 12005, 10000], True),
    ([12006, 10000], True),
    ([12005, 13003, 10000], False),  # back to this window first
    ([13003, 10000], False),
])
def test_the_home_key_in_full_screen_stops_the_video_when_the_setting_is_on(monkeypatch, on, windows, home):
    import xbmc
    import xbmcaddon

    from resources.lib.youtube import related
    from resources.lib.youtube.tv import window
    monkeypatch.setitem(xbmcaddon.SETTINGS, window.HOME_SETTING, on)
    win, calls, left = window.TVWindow(), [], list(windows)

    def current():
        if len(left) == 1:
            win.now_playing = False  # the last look: the video stops
        return left.pop(0)
    monkeypatch.setattr(xbmcgui, 'getCurrentWindowId', current)
    monkeypatch.setattr(related, 'tv_open', lambda: True)
    monkeypatch.setattr(win, 'close', lambda: calls.append('close'), raising=False)
    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', lambda self, timeout=0: False)
    monkeypatch.setattr(xbmc, 'Player', lambda: type('Player', (), {'stop': lambda self: calls.append('stop')})())
    win.now_playing = True
    win._watch_for_home()
    assert calls == (['stop', 'close'] if on and home else [])


def video_menu_labels(monkeypatch, hidden, in_tv=True):
    """The labels of a video tile's menu in the TV interface, with the menu_hidden setting naming `hidden`."""
    import xbmcaddon
    import xbmcgui

    from resources.lib.youtube import router
    from resources.lib.youtube.tv import window

    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_SETTING, '|'.join(hidden))
    monkeypatch.setitem(xbmcaddon.SETTINGS, router.MENU_HIDDEN_TV, in_tv)
    menus = []
    monkeypatch.setattr(xbmcgui.Dialog, 'contextmenu', lambda self, items: menus.append(items) or -1, raising=False)
    tile = dict(video('aaaaaaaaaaa'), channel='Chan', channel_id='UCcccccccccccccccccccccc')
    win = window.TVWindow()
    win.stack = [model.Screen({'ep': 'browse', 'id': 'FEsubscriptions'}, 'Subscriptions', lambda desc: page([]))]
    win.screen.rows = [model.Row('', [tile])]
    win.getControl = lambda control_id: type('List', (), {'getSelectedPosition': lambda s: 0})()
    win._context_menu()
    return menus[0]


def test_the_tv_interfaces_video_menu_leaves_out_what_the_setting_names(monkeypatch):
    """#1746: the TV interface's video menus offered the entries the menu_hidden setting leaves out."""
    every = video_menu_labels(monkeypatch, [])
    assert {'str30184', 'str30104', 'str30311', 'str30103'} <= set(every)
    kept = video_menu_labels(monkeypatch, ['quality', 'related', 'comments', 'channel', 'local_feeds'])
    assert not {'str30184', 'str30104', 'str30311', 'str30103', 'str30420'} & set(kept)
    assert len(kept) == len(every) - 5


def test_the_subsetting_keeps_every_entry_in_the_tv_interface(monkeypatch):
    assert 'str30184' in video_menu_labels(monkeypatch, ['quality'], in_tv=False)
