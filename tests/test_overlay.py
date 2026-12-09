import json
import os

import pytest
import xbmc
import xbmcgui
import xbmcvfs

from resources.lib.youtube import comments, kodi, overlay, parser, router


@pytest.fixture(autouse=True)
def nothing_playing(monkeypatch):
    monkeypatch.setattr(xbmc.Player, 'PLAYING', '')
    for key in (overlay.VIDEO_PROPERTY, overlay.PENDING_PROPERTY):
        xbmcgui.Window(10000).clearProperty(key)


def home(key):
    return xbmcgui.Window(10000).getProperty(key)


def test_the_service_names_the_add_ons_video_while_it_plays(monkeypatch):
    overlay.expect('abcdefghijk', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    player = overlay.NowPlaying()
    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    player.onAVStarted()
    assert home(overlay.VIDEO_PROPERTY) == 'abcdefghijk' and not home(overlay.PENDING_PROPERTY)
    player.onPlayBackStopped()
    assert not home(overlay.VIDEO_PROPERTY)


def test_the_service_matches_youtubes_own_addresses_by_path():
    """A live stream plays from YouTube's HLS address, which doesn't name the video."""
    overlay.expect('abcdefghijk', 'https://manifest.googlevideo.com/x.m3u8')
    xbmc.Player.PLAYING = 'https://manifest.googlevideo.com/x.m3u8'
    overlay.NowPlaying().onAVStarted()
    assert home(overlay.VIDEO_PROPERTY) == 'abcdefghijk'


def test_anything_else_playing_clears_the_name(monkeypatch):
    xbmcgui.Window(10000).setProperty(overlay.VIDEO_PROPERTY, 'abcdefghijk')
    monkeypatch.setattr(xbmc.Player, 'PLAYING', '/storage/videos/holiday.mkv')
    overlay.NowPlaying().onAVStarted()
    assert not home(overlay.VIDEO_PROPERTY)


def test_playing_a_video_tells_the_service_which_it_is(monkeypatch):
    from resources.lib.youtube import http

    class Api:
        hl = 'en'

        def player(self, video_id):
            return ({'streamingData': {'hlsManifestUrl': 'https://manifest.googlevideo.com/x.m3u8'},
                     'videoDetails': {'videoId': video_id, 'isLive': True}}, {'ua': 'UA'})

        def signed_in(self):
            return False
    monkeypatch.setattr(http, 'request', lambda *a, **k: None)
    plugin = router.Plugin(['plugin://plugin.video.youtube/play', '1', '?v=abcdefghijk'])
    plugin.api = Api()
    plugin.play()
    assert json.loads(home(overlay.PENDING_PROPERTY)) == {'v': 'abcdefghijk',
                                                          'path': 'https://manifest.googlevideo.com/x.m3u8'}


def open_overlay(monkeypatch, route, query='', chosen=None):
    """Run an overlay route; returns (tab, loaders) it opened the overlay with, or None, and the builtins run."""
    opened, builtins = [], []
    monkeypatch.setattr(overlay, 'show', lambda loaders, tab: opened.append((tab, loaders)) or chosen)
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    router.Plugin(['plugin://plugin.video.youtube/' + route, '-1', query]).dispatch()
    return (opened[0] if opened else None), builtins


def test_overlay_routes_open_on_their_tab_for_the_playing_video(monkeypatch):
    xbmcgui.Window(10000).setProperty(overlay.VIDEO_PROPERTY, 'abcdefghijk')
    (tab, loaders), _ = open_overlay(monkeypatch, 'overlay/related')
    assert tab == overlay.RELATED and set(loaders) == {overlay.COMMENTS, overlay.NEWEST_COMMENTS, overlay.RELATED,
                                                       overlay.REPLIES}
    (tab, _), _ = open_overlay(monkeypatch, 'overlay/comments')
    assert tab == overlay.COMMENTS


def test_overlay_says_so_when_nothing_of_the_add_ons_plays(monkeypatch):
    shown = []
    monkeypatch.setattr(router, '_notify', lambda message, error=False: shown.append(message))
    opened, _ = open_overlay(monkeypatch, 'overlay/comments')
    assert opened is None and shown == ['str30345']


def test_a_related_video_picked_in_the_overlay_plays_full_screen(monkeypatch):
    _, builtins = open_overlay(monkeypatch, 'overlay/related', '?v=abcdefghijk', chosen='bbbbbbbbbbb')
    assert builtins == ['PlayMedia(%s)' % router.url_for('play', v='bbbbbbbbbbb')]
    assert json.loads(home('youtube.fullscreen'))['v'] == 'bbbbbbbbbbb'


def comment(author, replies_token=None):
    return {'id': author, 'author': author, 'text': 'Text of ' + author, 'likes': '', 'published': '1 day ago',
            'replies': 0, 'replies_token': replies_token}


def test_overlay_pages_through_top_comments_and_replies(monkeypatch):
    fetched = []
    pages = {'TOP': ([comment('@a', 'REPLIES')], 'PAGE2'), 'PAGE2': ([comment('@b')], None),
             'REPLIES': ([comment('@a', 'REPLIES'), comment('@reply')], 'REPLIES2')}
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or desc)
    monkeypatch.setattr(comments, 'order_tokens', lambda resp: {comments.TOP: 'TOP'})
    monkeypatch.setattr(comments, 'parse_page', lambda resp: pages[resp['ctoken']])
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/comments', '?v=abcdefghijk')
    found, token = loaders[overlay.COMMENTS](None)
    [li] = found
    assert (li.getLabel(), li.label2, li.getProperty('text')) == ('@a', '1 day ago', 'Text of @a')
    assert li.getProperty('kind') == 'comment' and li.getProperty('replies_token') == 'REPLIES'
    assert token == 'PAGE2' and fetched[0] == {'ep': 'next', 'v': 'abcdefghijk'}
    found, token = loaders[overlay.COMMENTS](token)
    assert [i.getLabel() for i in found] == ['@b'] and token is None
    found, token = loaders[overlay.REPLIES]('REPLIES')
    assert [i.getLabel() for i in found] == ['@a', '@reply'] and token == 'REPLIES2'
    assert not found[0].getProperty('replies_token')  # the comment heading its replies opens its text instead


def test_overlay_pages_through_related_videos(monkeypatch):
    fetched = []
    related = parser._item_base('video', 'Another video', 'https://i.ytimg.com/vi/b/hq.jpg',
                                {'type': 'video', 'video_id': 'bbbbbbbbbbb'})
    related.update(channel='Chan', duration=125)
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or {})
    monkeypatch.setattr(parser, 'parse_page', lambda resp: {'shelves': [{'items': [related]}], 'continuation': 'MORE'})
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/related', '?v=abcdefghijk')
    [li], token = loaders[overlay.RELATED](None)
    assert (li.getLabel(), li.label2, li.getProperty('video_id'), li.getProperty('kind')) == (
        'Another video', 'Chan • 2:05', 'bbbbbbbbbbb', 'video')
    loaders[overlay.RELATED](token)
    assert fetched == [{'ep': 'next', 'v': 'abcdefghijk'}, {'ep': 'next', 'ctoken': 'MORE'}]


def test_overlay_lists_nothing_when_comments_are_off(monkeypatch):
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(comments, 'order_tokens', lambda resp: {})
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/comments', '?v=abcdefghijk')
    assert loaders[overlay.COMMENTS](None) == ([], None)


class FakeList:
    def __init__(self):
        self.items, self.selected = [], 0

    def reset(self):
        self.items = []

    def addItems(self, items):  # noqa: N802
        self.items.extend(items)

    def selectItem(self, position):  # noqa: N802
        self.selected = position

    def getSelectedPosition(self):  # noqa: N802
        return self.selected

    def getSelectedItem(self):  # noqa: N802
        return self.items[self.selected] if self.items else None


def window(monkeypatch, loaders, tab=overlay.COMMENTS):
    win = overlay.OverlayWindow(overlay.XML, '', 'Default', '1080i', loaders=loaders, tab=tab)
    listing, props = FakeList(), {}
    win.closed = False
    monkeypatch.setattr(win, 'getControl', lambda control_id: listing, raising=False)
    monkeypatch.setattr(win, 'setFocusId', lambda control_id: setattr(win, 'focus', control_id), raising=False)
    monkeypatch.setattr(win, 'getFocusId', lambda: getattr(win, 'focus', None), raising=False)
    monkeypatch.setattr(win, 'setProperty', props.__setitem__)
    monkeypatch.setattr(win, 'clearProperty', lambda key: props.pop(key, None))
    monkeypatch.setattr(win, 'close', lambda: setattr(win, 'closed', True), raising=False)
    return win, listing, props


class Key:
    def __init__(self, action_id):
        self.action_id = action_id

    def getId(self):  # noqa: N802
        return self.action_id


def test_the_order_button_switches_the_comments_between_top_and_newest(monkeypatch):
    """#1669: each order is loaded once; the button is labelled with the order it switches to."""
    loads = []
    loaders = {overlay.COMMENTS: lambda token: loads.append('top') or ([item('@top', kind='comment')], None),
               overlay.NEWEST_COMMENTS: lambda token: loads.append('new') or ([item('@new', kind='comment')], None)}
    win, listing, props = window(monkeypatch, loaders)
    win.onInit()
    assert props['can_order'] == '1' and props['order'] == 'str30313' and labels(listing) == ['@top']
    win.onClick(overlay.ORDER_BUTTON)
    assert props['order'] == 'str30312' and labels(listing) == ['@new']
    win.onClick(overlay.ORDER_BUTTON)
    assert labels(listing) == ['@top'] and loads == ['top', 'new']


def test_no_order_button_without_a_newest_first_loader(monkeypatch):
    win, _, props = window(monkeypatch, {overlay.COMMENTS: lambda token: ([], None)})
    win.onInit()
    assert props['can_order'] == ''


def test_overlay_comments_newest_first_take_youtubes_newest_token(monkeypatch):
    fetched = []
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or desc)
    monkeypatch.setattr(comments, 'order_tokens', lambda resp: {comments.TOP: 'TOP', comments.NEWEST: 'NEW'})
    monkeypatch.setattr(comments, 'parse_page', lambda resp: ([comment('@' + resp['ctoken'])], None))
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/comments', '?v=abcdefghijk')
    assert [li.getLabel() for li in loaders[overlay.NEWEST_COMMENTS](None)[0]] == ['@NEW']
    assert [li.getLabel() for li in loaders[overlay.COMMENTS](None)[0]] == ['@TOP']


def test_left_and_right_in_the_list_switch_tabs(monkeypatch):
    """#1669: Left and Right go to the tab before or after, and no further than the first or last."""
    loaders = {overlay.COMMENTS: lambda token: ([item('@a', kind='comment')], None),
               overlay.RELATED: lambda token: ([item('Video', kind='video', video_id='b')], None)}
    win, listing, props = window(monkeypatch, loaders)
    win.onInit()
    win.onAction(Key(2))
    assert props['tab'] == overlay.RELATED and labels(listing) == ['Video']
    win.onAction(Key(2))
    assert props['tab'] == overlay.RELATED
    win.onAction(Key(1))
    assert props['tab'] == overlay.COMMENTS and labels(listing) == ['@a']
    win.focus = overlay.TAB_BUTTONS[overlay.COMMENTS]  # on the tab buttons Kodi moves the focus itself
    win.onAction(Key(2))
    assert props['tab'] == overlay.COMMENTS


def item(label, **properties):
    li = xbmcgui.ListItem(label)
    for key, value in properties.items():
        li.setProperty(key, value)
    return li


def labels(listing):
    return [li.getLabel() for li in listing.items]


class Back:
    def getId(self):  # noqa: N802
        return 92


@pytest.mark.parametrize('event', ['onPlayBackStopped', 'onPlayBackEnded', 'onPlayBackError'])
def test_the_overlay_closes_when_playback_stops_or_ends(monkeypatch, event):
    """#1669: with no video left to sit beside, the overlay goes."""
    win, _, _ = window(monkeypatch, {})
    getattr(win.watcher, event)()
    assert win.closed and win.chosen is None


def test_overlay_window_loads_each_tab_once_and_plays_a_picked_video(monkeypatch):
    loads = []
    loaders = {overlay.COMMENTS: lambda token: loads.append('c') or ([item('@a', kind='comment')], None),
               overlay.RELATED: lambda token: loads.append('r') or ([item('Video', kind='video', video_id='b')], None)}
    win, listing, props = window(monkeypatch, loaders)
    win.onInit()
    assert props['tab'] == overlay.COMMENTS and win.focus == overlay.LIST
    win.onClick(overlay.TAB_BUTTONS[overlay.RELATED])
    win.onClick(overlay.TAB_BUTTONS[overlay.COMMENTS])
    win.onClick(overlay.TAB_BUTTONS[overlay.RELATED])
    assert loads == ['c', 'r'] and labels(listing) == ['Video']
    win.onClick(overlay.LIST)
    assert win.closed and win.chosen == 'b'


def test_show_more_adds_the_next_page_and_stays_on_the_place(monkeypatch):
    pages = {None: ([item('1', kind='video'), item('2', kind='video')], 'P2'), 'P2': ([item('3', kind='video')], None)}
    win, listing, _ = window(monkeypatch, {overlay.RELATED: lambda token: pages[token]}, tab=overlay.RELATED)
    win.onInit()
    assert labels(listing) == ['1', '2', 'str30347']
    listing.selected = 2
    win.onClick(overlay.LIST)
    assert labels(listing) == ['1', '2', '3'] and listing.selected == 2


def test_a_comment_with_replies_opens_them_and_back_returns(monkeypatch):
    replies = []
    loaders = {overlay.COMMENTS: lambda token: ([item('@a', kind='comment', author='@a', replies_token='R')], None),
               overlay.REPLIES: lambda token: replies.append(token) or ([item('@a', kind='comment'),
                                                                         item('@reply', kind='comment')], None)}
    win, listing, props = window(monkeypatch, loaders)
    win.onInit()
    win.onClick(overlay.LIST)
    assert replies == ['R'] and labels(listing) == ['@a', '@reply'] and props['heading'] == 'str30348'
    win.onAction(Back())
    assert not win.closed and labels(listing) == ['@a'] and props['heading'] == ''
    win.onAction(Back())
    assert win.closed and win.chosen is None


def test_a_comment_without_replies_shows_its_whole_text(monkeypatch):
    shown = []
    monkeypatch.setattr(xbmcgui.Dialog, 'textviewer', lambda self, heading, text, *a: shown.append((heading, text)),
                        raising=False)
    loaders = {overlay.COMMENTS: lambda token: ([item('@a', kind='comment', author='@a', text='Long text')], None)}
    win, _, _ = window(monkeypatch, loaders)
    win.onInit()
    win.onClick(overlay.LIST)
    assert shown == [('@a', 'Long text')] and not win.closed


def test_overlay_window_focuses_the_tab_when_it_has_nothing(monkeypatch):
    win, _, props = window(monkeypatch, {overlay.COMMENTS: lambda token: ([], None)})
    win.onInit()
    assert props['empty'] == '1' and win.focus == overlay.TAB_BUTTONS[overlay.COMMENTS]


def test_the_overlay_layout_is_made_for_the_skins_fonts(monkeypatch):
    from resources.lib.youtube.tv import skin
    monkeypatch.setattr(skin, 'current_fonts', lambda roles=None: dict.fromkeys(roles, 'font_x'))
    folder = overlay.prepare()
    with open(os.path.join(folder, 'resources', 'skins', 'Default', '1080i', overlay.XML), encoding='utf-8') as f:
        xml = f.read()
    assert '<font>font_x</font>' in xml
    assert '@font:' not in xml and '@include:' not in xml and '@media@' not in xml


@pytest.mark.parametrize('choice, keys', [
    (0, None),
    (1, ['<keyboard><i>', '<remote><info>']),
    (2, ['<keyboard><c>', '<remote><title>']),
    (6, ['<remote><blue>']),
])
def test_the_overlay_button_setting_writes_a_keymap(choice, keys):
    xml = overlay.keymap_xml(choice)
    if keys is None:
        assert xml is None
        return
    assert xml.startswith('<keymap><FullscreenVideo>')
    assert all(key in xml for key in keys) and overlay.OPEN_COMMAND in xml


def test_the_keymap_follows_the_setting_and_kodi_reloads_it(monkeypatch):
    import xbmcaddon
    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    path = xbmcvfs.translatePath(overlay.KEYMAP_FILE)
    xbmcaddon.SETTINGS[overlay.KEYMAP_SETTING] = 3
    overlay.apply_keymap()
    overlay.apply_keymap()  # unchanged: nothing to reload
    assert os.path.exists(path) and builtins == ['Action(reloadkeymaps)']
    xbmcaddon.SETTINGS[overlay.KEYMAP_SETTING] = 0
    overlay.apply_keymap()
    assert not os.path.exists(path) and builtins == ['Action(reloadkeymaps)'] * 2
    assert kodi.setting_int(overlay.KEYMAP_SETTING) == 0
