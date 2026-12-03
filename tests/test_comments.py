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
    assert xbmcplugin.ENDED == [True]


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
