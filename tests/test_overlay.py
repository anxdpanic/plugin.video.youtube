import json

import pytest
import xbmc
import xbmcgui

from resources.lib.youtube import comments, overlay, parser, router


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
    assert tab == overlay.RELATED and set(loaders) == {overlay.COMMENTS, overlay.RELATED}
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


def test_overlay_lists_top_comments_and_related_videos(monkeypatch):
    fetched = []
    comment = {'author': '@someone', 'text': 'Great video', 'likes': '', 'published': '1 day ago', 'replies': 0}
    related = parser._item_base('video', 'Another video', 'https://i.ytimg.com/vi/b/hq.jpg',
                                {'type': 'video', 'video_id': 'bbbbbbbbbbb'})
    related.update(channel='Chan', duration=125)
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: fetched.append(desc) or {})
    monkeypatch.setattr(comments, 'order_tokens', lambda resp: {comments.TOP: 'TOP'})
    monkeypatch.setattr(comments, 'parse_page', lambda resp: ([comment], None))
    monkeypatch.setattr(parser, 'parse_page', lambda resp: {'shelves': [{'items': [related]}], 'continuation': None})
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/comments', '?v=abcdefghijk')
    [li] = loaders[overlay.COMMENTS]()
    assert (li.getLabel(), li.label2, li.getProperty('text')) == ('@someone', '1 day ago', 'Great video')
    assert {'ep': 'next', 'ctoken': 'TOP'} in fetched
    [li] = loaders[overlay.RELATED]()
    assert (li.getLabel(), li.label2, li.getProperty('video_id')) == ('Another video', 'Chan • 2:05',
                                                                             'bbbbbbbbbbb')


def test_overlay_lists_nothing_when_comments_are_off(monkeypatch):
    monkeypatch.setattr(router.Plugin, 'fetch', lambda self, desc, use_cache=True: {})
    monkeypatch.setattr(comments, 'order_tokens', lambda resp: {})
    (_, loaders), _ = open_overlay(monkeypatch, 'overlay/comments', '?v=abcdefghijk')
    assert loaders[overlay.COMMENTS]() == []


class FakeList:
    def __init__(self):
        self.items, self.selected = [], 0

    def reset(self):
        self.items = []

    def addItems(self, items):  # noqa: N802
        self.items.extend(items)

    def getSelectedItem(self):  # noqa: N802
        return self.items[self.selected] if self.items else None


def window(monkeypatch, loaders, tab=overlay.COMMENTS):
    win = overlay.OverlayWindow(overlay.XML, '', 'Default', '1080i', loaders=loaders, tab=tab)
    listing, props = FakeList(), {}
    win.closed = False
    monkeypatch.setattr(win, 'getControl', lambda control_id: listing, raising=False)
    monkeypatch.setattr(win, 'setFocusId', lambda control_id: setattr(win, 'focus', control_id), raising=False)
    monkeypatch.setattr(win, 'setProperty', props.__setitem__)
    monkeypatch.setattr(win, 'clearProperty', lambda key: props.pop(key, None))
    monkeypatch.setattr(win, 'close', lambda: setattr(win, 'closed', True), raising=False)
    return win, listing, props


def test_overlay_window_loads_each_tab_once_and_plays_a_picked_video(monkeypatch):
    loads = []
    video = xbmcgui.ListItem('Another video')
    video.setProperty('video_id', 'bbbbbbbbbbb')
    loaders = {overlay.COMMENTS: lambda: loads.append('c') or [xbmcgui.ListItem('@someone')],
               overlay.RELATED: lambda: loads.append('r') or [video]}
    win, listing, props = window(monkeypatch, loaders)
    win.onInit()
    assert props['tab'] == overlay.COMMENTS and win.focus == overlay.LIST
    win.onClick(overlay.LIST)  # a comment: nothing to play
    assert not win.closed
    win.onClick(overlay.TAB_BUTTONS[overlay.RELATED])
    win.onClick(overlay.TAB_BUTTONS[overlay.COMMENTS])
    win.onClick(overlay.TAB_BUTTONS[overlay.RELATED])
    assert loads == ['c', 'r'] and listing.items == [video]
    win.onClick(overlay.LIST)
    assert win.closed and win.chosen == 'bbbbbbbbbbb'


def test_overlay_window_focuses_the_tab_when_it_has_nothing(monkeypatch):
    win, _, props = window(monkeypatch, {overlay.COMMENTS: lambda: [], overlay.RELATED: lambda: []})
    win.onInit()
    assert props['empty'] == '1' and win.focus == overlay.TAB_BUTTONS[overlay.COMMENTS]


def test_back_closes_the_overlay(monkeypatch):
    win, _, _ = window(monkeypatch, {})

    class Action:
        def getId(self):  # noqa: N802
            return 92
    win.onAction(Action())
    assert win.closed and win.chosen is None
