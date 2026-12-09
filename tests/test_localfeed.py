import xbmcgui
import xbmcplugin

from resources.lib.youtube import descriptions, http, localfeed, localsubs, router

A = 'UCaaaaaaaaaaaaaaaaaaaaaa'
B = 'UCbbbbbbbbbbbbbbbbbbbbbb'


def feed(channel_id, name, videos):
    """A channel's feed as YouTube serves it: videos is [(video id, title, published, short)]."""
    entries = ''.join(
        '<entry><id>yt:video:{v}</id><yt:videoId>{v}</yt:videoId><yt:channelId>{c}</yt:channelId>'
        '<title>{t}</title><link rel="alternate" href="https://www.youtube.com/{path}"/>'
        '<author><name>{n}</name><uri>https://www.youtube.com/channel/{c}</uri></author>'
        '<published>{p}</published><updated>{p}</updated>'
        '<media:group><media:title>{t}</media:title>'
        '<media:thumbnail url="https://i1.ytimg.com/vi/{v}/hqdefault.jpg" width="480" height="360"/>'
        '<media:description>About {t}</media:description>'
        '<media:community><media:statistics views="{views}"/></media:community></media:group></entry>'.format(
            v=video_id, c=channel_id, t=title, n=name, p=published, views=len(title),
            path=('shorts/' if short else 'watch?v=') + video_id)
        for video_id, title, published, short in videos)
    return ('<?xml version="1.0" encoding="UTF-8"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
            'xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">'
            '<title>%s</title>%s</feed>' % (name, entries)).encode('utf-8')


FEEDS = {
    A: feed(A, 'Alpha', [('a2xxxxxxxxx', 'Alpha two', '2026-12-08T10:00:00+00:00', False),
                         ('a1xxxxxxxxx', 'Alpha one', '2026-12-01T10:00:00+00:00', True)]),
    B: feed(B, 'Beta', [('b1xxxxxxxxx', 'Beta one', '2026-12-05T10:00:00+00:00', False)]),
}


def test_a_channel_feed_gives_its_videos_with_their_times():
    videos = localfeed.parse(FEEDS[A])
    assert videos[0] == {'id': 'a2xxxxxxxxx', 'title': 'Alpha two', 'published': '2026-12-08T10:00:00+00:00',
                         'channel': 'Alpha', 'channel_id': A,
                         'thumb': 'https://i1.ytimg.com/vi/a2xxxxxxxxx/hqdefault.jpg',
                         'description': 'About Alpha two', 'views': 9, 'short': False}
    assert videos[1]['short']  # its link is a Shorts one


def test_a_reply_that_isnt_a_feed_counts_as_a_failed_read(monkeypatch):
    monkeypatch.setattr(http, 'request', lambda url, **kwargs: (200, b'<html>Error</html'))
    try:
        localfeed.read_channel(B)
    except http.HTTPError:
        return
    raise AssertionError('no error')


def test_channels_never_read_come_first_then_the_stalest():
    channels = {A: {'read': 1000, 'videos': []}, B: {'read': 500, 'videos': []},
                'UCfresh': {'read': 2000 + localfeed.REFRESH, 'videos': []}}
    assert localfeed.due([A, B, 'UCnew', 'UCfresh'], channels, now=1000 + localfeed.REFRESH) == ['UCnew', B, A]


def test_the_service_reads_the_most_due_channel_at_background_pace_and_keeps_it():
    reads = []
    refresher = localfeed.Refresher(lambda: [A, B],
                                    lambda channel_id, priority: reads.append((channel_id, priority)) or
                                    localfeed.parse(FEEDS[channel_id]))
    assert refresher.tick(now=100) == A and refresher.tick(now=101) == B and refresher.tick(now=102) is None
    assert reads == [(A, http.BACKGROUND), (B, http.BACKGROUND)]
    assert [v['id'] for v in localfeed.newest([A, B], localfeed.kept())] == ['a2xxxxxxxxx', 'b1xxxxxxxxx',
                                                                            'a1xxxxxxxxx']
    assert refresher.tick(now=100 + localfeed.REFRESH) == A  # read again once REFRESH has passed


def test_a_failed_read_keeps_what_the_channel_gave_before_and_waits_its_turn():
    localfeed.keep({A: localfeed.parse(FEEDS[A])}, now=1)

    def fail(channel_id, priority):
        raise http.HTTPError(500)

    assert localfeed.Refresher(lambda: [A], fail).tick(now=1 + localfeed.REFRESH) == A
    assert len(localfeed.kept()[A]['videos']) == 2
    assert localfeed.due([A], localfeed.kept(), now=2 + localfeed.REFRESH) == []


def test_a_short_list_is_read_as_the_feed_opens_a_long_one_is_left_to_the_service():
    read = []

    def reader(channel_id):
        read.append(channel_id)
        return localfeed.parse(FEEDS[A])

    channels = localfeed.read_unread([A], reader)
    assert read == [A] and A in channels
    many = ['UC%022d' % n for n in range(localfeed.READ_AT_OPEN + 1)]
    localfeed.read_unread(many, reader)
    assert read == [A]


def follow_and_keep(monkeypatch, ids=(A, B)):
    localsubs.add([{'id': channel_id, 'title': channel_id} for channel_id in ids])
    localfeed.keep({channel_id: localfeed.parse(FEEDS[channel_id]) for channel_id in ids})
    monkeypatch.setattr(localfeed, 'read_channel', lambda channel_id, priority=None: [])


def feed_listing(query=''):
    xbmcplugin.reset()
    router.Plugin(['plugin://plugin.video.youtube/local/feed/', '1', query]).dispatch()
    return [url for url, _, _ in xbmcplugin.ITEMS]


def test_new_uploads_lists_the_kept_feed_with_its_descriptions_and_upload_times(monkeypatch):
    follow_and_keep(monkeypatch)
    assert [u.split('v=')[1] for u in feed_listing()] == ['a2xxxxxxxxx', 'b1xxxxxxxxx', 'a1xxxxxxxxx']
    kept = descriptions.Descriptions().get('b1xxxxxxxxx')
    assert kept['d'] == 'About Beta one' and kept['c'] == B and kept['u'] == '2026-12-05T10:00:00Z'


def test_new_uploads_pages_on(monkeypatch):
    follow_and_keep(monkeypatch)
    monkeypatch.setattr(router, 'LOCAL_FEED_PAGE', 2)
    urls = feed_listing()
    assert len(urls) == 3 and urls[-1] == router.url_for('local/feed', offset=2, n=2)
    assert [url.split('v=')[1] for url in feed_listing('?offset=2&n=2')] == ['a1xxxxxxxxx']


def test_new_uploads_says_how_far_the_service_has_read_a_long_list(monkeypatch):
    follow_and_keep(monkeypatch, (A,))
    localsubs.add([{'id': 'UC%022d' % n, 'title': str(n)} for n in range(localfeed.READ_AT_OPEN + 1)])
    del xbmcgui.NOTIFICATIONS[:]
    assert len(feed_listing()) == 2  # what's been read so far
    assert 'str30386' in str(xbmcgui.NOTIFICATIONS)


def test_no_uploads_says_so(monkeypatch):
    del xbmcgui.NOTIFICATIONS[:]
    assert feed_listing() == []
    assert 'str30385' in str(xbmcgui.NOTIFICATIONS)


def test_the_tv_interface_lists_the_feed_in_rows(monkeypatch):
    from resources.lib.youtube.tv import model, window
    follow_and_keep(monkeypatch)
    rows = window.TVWindow()._local_feed_rows()
    assert [i['id'] for row in rows for i in row.items] == ['a2xxxxxxxxx', 'b1xxxxxxxxx', 'a1xxxxxxxxx']
    assert all(row.grid for row in rows) and len(rows[0].items) <= model.GRID_COLUMNS
    localfeed.keep({A: [], B: []})
    assert window.TVWindow()._local_feed_rows()[0].items[0]['title'] == 'str30385'
