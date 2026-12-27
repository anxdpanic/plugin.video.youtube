import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib.youtube import comments, router


def reload(token):
    return {'continuations': [{'reloadContinuationData': {'continuation': token}}]}


def watch_page(top='TOP', newest='NEW'):
    """The TV client's watch page with its Comments panel, as next returns it."""
    menu = {'sortFilterSubMenuRenderer': {'subMenuItems': [
        {'title': 'Top', 'selected': True, 'continuation': {'reloadContinuationData': {'continuation': top}}},
        {'title': 'Newest', 'continuation': {'reloadContinuationData': {'continuation': newest}}}]}}
    section = dict(reload(top), sectionIdentifier='comment-item-section')
    return {'engagementPanels': [
        {'engagementPanelSectionListRenderer': {'content': {'structuredDescriptionContentRenderer': {}}}},
        {'engagementPanelSectionListRenderer': {
            'header': {'engagementPanelTitleHeaderRenderer': {'title': {'runs': [{'text': 'Comments'}]},
                                                              'menu': menu}},
            'content': {'sectionListRenderer': {'contents': [{'itemSectionRenderer': section}]}}}}]}


def comment(comment_id, text, replies=0, likes='149', published='2 days ago'):
    renderer = {'commentId': comment_id, 'authorText': {'simpleText': '@' + comment_id},
                'authorThumbnail': {'thumbnails': [{'url': '//yt3.ggpht.com/a=s48', 'width': 48, 'height': 48}]},
                'contentText': {'runs': [{'text': text}]}, 'publishedTimeText': {'simpleText': published},
                'voteCount': {'simpleText': likes} if likes else {}}
    if replies:
        renderer['replyCount'] = replies
        panel = {'engagementPanelSectionListRenderer': {'content': {'sectionListRenderer': {'contents': [
            {'itemSectionRenderer': reload('R-' + comment_id)}]}}}}
        renderer['detailViewEndpoint'] = {'showEngagementPanelEndpoint': {'engagementPanel': panel}}
    return renderer


def comments_page(entries, token=None):
    body = {'contents': entries, 'sectionIdentifier': 'comment-item-section'}
    if token:
        body['continuations'] = [{'nextContinuationData': {'continuation': token}}]
    return {'continuationContents': {'itemSectionContinuation': body}}


def thread(renderer):
    return {'commentThreadRenderer': {'comment': {'commentRenderer': renderer}}}


def test_order_tokens_come_from_the_panel_menu():
    assert comments.order_tokens(watch_page()) == {'top': 'TOP', 'newest': 'NEW'}


def test_no_comment_panel_means_comments_are_off():
    assert comments.order_tokens({'engagementPanels': [{'engagementPanelSectionListRenderer': {}}]}) == {}


def test_parse_page_reads_threads_and_the_next_page():
    resp = comments_page([thread(comment('a', 'Line one\r\nLine two', replies=3)), thread(comment('b', 'Hi'))], 'P2')
    found, token = comments.parse_page(resp)
    assert token == 'P2'
    assert found[0]['author'] == '@a' and found[0]['text'] == 'Line one\nLine two'
    assert found[0]['replies'] == 3 and found[0]['replies_token'] == 'R-a'
    assert found[0]['likes'] == '149' and found[0]['published'] == '2 days ago'
    assert found[1]['replies'] == 0 and found[1]['replies_token'] is None


def test_a_replies_page_starts_with_the_comment_on_its_own():
    resp = comments_page([{'commentRenderer': comment('a', 'Parent', replies=2)}, thread(comment('r1', 'Reply'))])
    assert [c['id'] for c in comments.parse_page(resp)[0]] == ['a', 'r1']


def _run(monkeypatch, query, pages):
    for string_id in (30315, 30316, 30317):
        monkeypatch.setitem(xbmcaddon.STRINGS, string_id, xbmcaddon.english(string_id))
    fetched = []

    def fetch(self, desc, use_cache=True):
        fetched.append(desc)
        return pages[desc.get('ctoken') or desc['v']]
    monkeypatch.setattr(router.Plugin, 'fetch', fetch)
    router.Plugin(['plugin://plugin.video.youtube/comments/', '1', query]).dispatch()
    return fetched


def test_comments_list_top_first_with_newest_as_a_switch_and_next_page(monkeypatch):
    pages = {'abcdefghijk': watch_page(),
             'TOP': comments_page([thread(comment('a', 'First\nsecond line', replies=2)),
                                   thread(comment('b', 'Plain', likes=''))], 'P2')}
    _run(monkeypatch, '?v=abcdefghijk', pages)
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    labels = [li.label for _, li, _ in xbmcplugin.ITEMS]
    folders = [f for _, _, f in xbmcplugin.ITEMS]
    assert urls[0] == router.url_for('comments', v='abcdefghijk', sort='newest')
    assert labels[1:3] == ['First second line', 'Plain']
    assert xbmcplugin.ITEMS[1][1].label2 == '@a • 149 likes • 2 days ago • 2 replies'
    assert xbmcplugin.ITEMS[2][1].label2 == '@b • 2 days ago'
    assert urls[1] == router.url_for('comments', v='abcdefghijk', ctoken='R-a', parent='a') and folders[1]
    assert urls[2] == router.url_for('comments/read', c='b') and not folders[2]
    assert urls[3] == router.url_for('comments', v='abcdefghijk', ctoken='P2', n=2)
    assert all(li.has_video_tag for _, li, _ in xbmcplugin.ITEMS)  # Kodi gives no overlay without one (#1767)
    assert xbmcplugin.ENDED == [True]


def test_a_comments_details_and_full_text_are_its_plot_for_the_info_panel(monkeypatch):
    pages = {'abcdefghijk': watch_page(),
             'TOP': comments_page([thread(comment('a', 'First\nsecond line', replies=2)),
                                   thread(comment('b', 'Plain', likes='', published=''))])}
    _run(monkeypatch, '?v=abcdefghijk', pages)
    first, plain = (li.tag for _, li, _ in xbmcplugin.ITEMS[1:3])
    assert first.getTitle() == '@a'
    assert first.getPlot() == '[B]@a[/B]\n149 likes • 2 days ago • 2 replies\n\nFirst\nsecond line'
    assert plain.getPlot() == '[B]@b[/B]\n\nPlain'  # no details line when it has none


def test_newest_first_offers_top_comments_back(monkeypatch):
    pages = {'abcdefghijk': watch_page(), 'NEW': comments_page([thread(comment('n', 'New'))])}
    fetched = _run(monkeypatch, '?v=abcdefghijk&sort=newest', pages)
    assert fetched[-1] == {'ep': 'next', 'ctoken': 'NEW'}
    assert xbmcplugin.ITEMS[0][0] == router.url_for('comments', v='abcdefghijk')


def test_replies_start_with_the_comment_itself_which_does_not_open_them_again(monkeypatch):
    pages = {'R-a': comments_page([{'commentRenderer': comment('a', 'Parent', replies=1)},
                                   thread(comment('r1', 'Reply'))])}
    _run(monkeypatch, '?v=abcdefghijk&ctoken=R-a&parent=a', pages)
    urls = [u for u, _, _ in xbmcplugin.ITEMS]
    assert urls == [router.url_for('comments/read', c='a'), router.url_for('comments/read', c='r1')]
    assert xbmcplugin.ITEMS[0][1].properties['SpecialSort'] == 'top'


def test_comments_turned_off_says_so(monkeypatch):
    _run(monkeypatch, '?v=abcdefghijk', {'abcdefghijk': {}})
    assert xbmcgui.NOTIFICATIONS and xbmcgui.NOTIFICATIONS[-1][1] == 'str30314'
    assert xbmcplugin.ENDED == [False] and not xbmcplugin.ITEMS


def test_reading_a_comment_shows_its_full_text(monkeypatch):
    shown = []
    monkeypatch.setattr(xbmcgui.Dialog, 'textviewer', lambda self, heading, text, **kw: shown.append((heading, text)),
                        raising=False)
    monkeypatch.setitem(xbmc.INFO_LABELS, 'ListItem.Property(comment)', 'Line one\nLine two')
    monkeypatch.setitem(xbmc.INFO_LABELS, 'ListItem.Property(author)', '@a')
    router.Plugin(['plugin://plugin.video.youtube/comments/read/', '1', '?c=a']).dispatch()
    assert shown == [('@a', 'Line one\nLine two')]


def test_video_menu_offers_comments_unless_upcoming():
    item = {'live': False, 'short': False, 'channel': 'C'}
    labels = [label for label, _ in router._video_menu(item, 'abcdefghijk', None)]
    assert 'str30311' in labels
    assert 'str30311' not in [label for label, _ in router._video_menu(dict(item, upcoming=True), 'abcdefghijk', None)]


# The TV interface: comments as a screen of its own window.

def _comment(comment_id, text='Text', replies=0, likes='149'):
    return comments.parse_comment(comment(comment_id, text, replies=replies, likes=likes))


def _pager(pages_by_token):
    calls = []

    def load(token):
        calls.append(token)
        return pages_by_token[token]
    load.calls = calls
    return load


def test_comments_screen_is_the_switch_then_rows_of_comments_that_load_more():
    from resources.lib.youtube.tv import model

    load = _pager({'TOP': ([_comment(c) for c in 'abcde'], 'P2'), 'P2': ([_comment(c) for c in 'efghi'], None)})
    switch = {'kind': 'action', 'title': 'Newest first', 'target': {'type': 'comments_order', 'order': 'newest'}}
    screen = model.CommentsScreen('Video', 'TOP', load, 'Top comments', switch, fanart='thumb.jpg').open()
    assert [r.items[0]['title'] for r in screen.rows[:1]] == ['Newest first']
    assert [[i['id'] for i in r.items] for r in screen.rows[1:]] == [list('abcd'), ['e']]
    assert screen.rows[1].title == 'Top comments' and screen.rows[2].title == ''
    screen.ensure(1)
    assert [[i['id'] for i in r.items] for r in screen.rows[1:]] == [list('abcd'), list('efgh'), ['i']]
    assert not screen.can_grow() and load.calls == ['TOP', 'P2']
    first = screen.rows[1].items[0]
    assert first['kind'] == 'comment' and first['title'] == '@a' and first['fanart'] == 'thumb.jpg'
    assert screen.refresh() is screen and len(screen.rows) == 4  # Back keeps what was loaded


def test_replies_screen_starts_with_the_comment_on_a_row_of_its_own():
    from resources.lib.youtube.tv import model

    load = _pager({'R-a': ([_comment('a', replies=2), _comment('r1'), _comment('r2')], None)})
    screen = model.CommentsScreen('Video', 'R-a', load, '2 replies', parent='a').open()
    assert [[i['id'] for i in r.items] for r in screen.rows] == [['a'], ['r1', 'r2']]
    assert screen.rows[0].items[0]['heading'] and not screen.rows[1].items[0]['heading']
    assert screen.rows[1].title == '2 replies'


def test_comment_tile_shows_the_text_and_the_details(english):
    from resources.lib.youtube.tv import items, model

    english(30315, 30316, 30317)
    screen = model.CommentsScreen('Video', None, None, fanart='thumb.jpg')
    li = items.comment_tile(screen.comment_item(_comment('a', 'Line one\nLine two', replies=3)))
    assert li.label == '@a' and li.label2 == '149 likes • 2 days ago • 3 replies'
    assert li.properties['comment_tile'] == '1' and li.properties['text'] == 'Line one Line two'
    assert li.properties['plot'] == '149 likes • 2 days ago • 3 replies\nLine one\nLine two'
    assert li.art == {'icon': 'https://yt3.ggpht.com/a=s800', 'fanart': 'thumb.jpg'}
    plain = items.comment_tile(screen.comment_item(dict(_comment('b', likes=''), thumb='', published='')))
    assert plain.label2 == '' and plain.properties['plot'] == 'Text' and plain.art['icon'].endswith('icon_account.png')


def _comments_window(monkeypatch, pages_by_desc):
    from resources.lib.youtube.tv import window

    win = window.TVWindow()
    monkeypatch.setattr(win.pages, 'fetch', lambda desc, use_cache=True: pages_by_desc[desc.get('ctoken') or desc['v']])
    pushed = []
    monkeypatch.setattr(win, '_push', lambda screen, **kw: pushed.append(screen.open()))
    return win, pushed


def _video_tile():
    from resources.lib.youtube import parser

    item = parser._item_base('video', 'A video', 'https://i.ytimg.com/v.jpg',
                             {'type': 'video', 'video_id': 'abcdefghijk'})
    item.update(id='abcdefghijk')
    return item


def test_window_opens_comments_on_its_own_screen_top_first(english, monkeypatch):
    from resources.lib.youtube.tv import items

    english(30312, 30313)
    win, pushed = _comments_window(monkeypatch, {
        'abcdefghijk': watch_page(), 'TOP': comments_page([thread(comment('a', 'Hi'))])})
    win._open_comments(_video_tile())
    screen, = pushed
    assert screen.title == 'A video' and screen.fanart == 'https://i.ytimg.com/v.jpg'
    switch = screen.rows[0].items[0]
    assert switch['title'] == 'Newest first' and switch['target'] == {'type': 'comments_order', 'order': 'newest'}
    assert items.action_tile(switch).art['fanart'] == 'https://i.ytimg.com/v.jpg'  # the video behind it too
    assert screen.rows[1].title == 'Top comments' and screen.rows[1].items[0]['id'] == 'a'


def test_window_says_when_a_video_has_its_comments_off(monkeypatch):
    win, pushed = _comments_window(monkeypatch, {'abcdefghijk': {}})
    win._open_comments(_video_tile())
    assert not pushed and xbmcgui.NOTIFICATIONS[-1][1] == 'str30314'


def test_window_switches_the_order_in_place(english, monkeypatch):
    english(30312, 30313)
    win, pushed = _comments_window(monkeypatch, {
        'abcdefghijk': watch_page(), 'TOP': comments_page([thread(comment('a', 'Hi'))]),
        'NEW': comments_page([thread(comment('n', 'New'))])})
    win._open_comments(_video_tile())
    win.stack = ['earlier screen', pushed[0]]
    focus = []
    monkeypatch.setattr(win, '_show_rows', lambda: None)
    monkeypatch.setattr(win, 'setFocusId', focus.append, raising=False)
    win._activate(pushed[0].rows[0].items[0])
    screen = win.stack[-1]
    assert len(win.stack) == 2 and win.top == 0 and focus == [200]
    assert screen.rows[0].items[0]['title'] == 'Top comments' and screen.rows[1].title == 'Newest first'
    assert screen.rows[1].items[0]['id'] == 'n'


def test_window_opens_replies_or_shows_a_whole_comment(english, monkeypatch):
    from resources.lib.youtube.tv import model

    english(30315, 30316)
    shown = []
    monkeypatch.setattr(xbmcgui.Dialog, 'textviewer', lambda self, heading, text, **kw: shown.append((heading, text)),
                        raising=False)
    win, pushed = _comments_window(monkeypatch, {
        'R-a': comments_page([{'commentRenderer': comment('a', 'Parent', replies=2)}, thread(comment('r1', 'Reply'))])})
    screen = model.CommentsScreen('A video', None, None, fanart='thumb.jpg')
    win.stack = [screen]
    win._activate(screen.comment_item(_comment('a', 'Parent', replies=2)))
    replies, = pushed
    assert replies.title == 'A video' and replies.rows[1].title == '2 replies' and replies.fanart == 'thumb.jpg'
    win._activate(replies.rows[0].items[0])  # the heading: its text, not its replies again
    win._activate(replies.rows[1].items[0])
    assert shown == [('@a', 'Parent'), ('@r1', 'Reply')] and len(pushed) == 1


def test_window_menu_opens_comments_in_the_window(monkeypatch):
    from resources.lib.youtube.tv import model, window

    win = window.TVWindow()
    item = _video_tile()
    row = model.Row('', [item])
    opened = []
    monkeypatch.setattr(win, '_row', lambda slot: row)
    monkeypatch.setattr(win, 'getControl', lambda control_id: type('C', (), {'getSelectedPosition': lambda s: 0})(),
                        raising=False)
    monkeypatch.setattr(win, '_open_comments', opened.append)
    labels = []

    def menu(self, choices):
        labels.extend(choices)
        return choices.index('str30311')
    monkeypatch.setattr(xbmcgui.Dialog, 'contextmenu', menu, raising=False)
    win._context_menu()
    assert opened == [item]


def test_comment_tiles_draw_the_picture_and_the_text_fading_out():
    import os
    import xml.etree.ElementTree as ET

    from resources.lib.youtube.tv import skin

    path = os.path.join(os.path.dirname(skin.__file__), '..', '..', '..', 'tv', 'youtube-tv.xml')
    with open(path) as f:
        xml = skin.render(f.read(), {}, '/media', '/icon.png')
    row = ET.fromstring(xml).find(".//control[@id='200']")
    shown = 'String.IsEqual(ListItem.Property(comment_tile),1)'
    group = next(g for g in row.iter('control') if g.findtext('visible') == shown)
    picture, text, fade = group.findall('control')
    assert picture.get('type') == 'image' and 'ListItem.Art(icon)' in picture.findtext('texture')
    assert text.get('type') == 'textbox' and text.findtext('label') == '$INFO[ListItem.Property(text)]'
    assert text.find('autoscroll') is None  # only the details panel scrolls
    # The text's last lines fade into the tile's own colour, over the bottom of the text box.
    tile = next(c for c in row.find('focusedlayout').iter('control')
                if 'tile_mask' in ((c.find('texture') is not None and c.find('texture').get('diffuse')) or '')
                and c.findtext('texture').endswith('white.png'))
    assert fade.findtext('texture') == '/media/fade_v.png'
    assert fade.find('texture').get('colordiffuse') == tile.find('texture').get('colordiffuse')
    text_bottom = int(text.findtext('top')) + int(text.findtext('height'))
    assert fade.findtext('left') == text.findtext('left') and fade.findtext('width') == text.findtext('width')
    assert int(fade.findtext('top')) < text_bottom <= int(fade.findtext('top')) + int(fade.findtext('height'))
