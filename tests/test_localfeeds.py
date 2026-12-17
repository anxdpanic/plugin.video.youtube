import xbmcgui
import xbmcplugin
from test_localfeed import FEEDS, A, B

from resources.lib.youtube import allsubs, icons, localfeed, localfeeds, pages, router

C = 'UCcccccccccccccccccccccc'


def dialogs(monkeypatch, names=(), picked=None, confirm=True):
    """Answer the feed dialogs: each input with the next of `names`, the feeds' multiselect with `picked` (also
    recording what it was offered), yes/no with `confirm`."""
    offered = []
    answers = list(names)
    monkeypatch.setattr(xbmcgui.Dialog, 'input', lambda self, heading, defaultt='', **kw: answers.pop(0))
    monkeypatch.setattr(xbmcgui.Dialog, 'multiselect',
                        lambda self, heading, items, preselect=None, **kw: offered.append((items, preselect)) or picked)
    monkeypatch.setattr(xbmcgui.Dialog, 'yesno', lambda self, heading, message, **kw: confirm)
    return offered


def test_feeds_keep_their_channels_by_name_and_a_channel_can_be_in_several():
    music = localfeeds.create('music', now=1)
    news = localfeeds.create('News', now=2)
    localfeeds.set_membership(A, 'Alpha', {music, news})
    localfeeds.set_membership(B, 'Beta', {music})
    assert [feed['name'] for feed in localfeeds.feeds()] == ['music', 'News']
    assert localfeeds.channel_ids(music) == [A, B] and localfeeds.containing(A) == {music, news}
    assert localfeeds.all_channel_ids() == [A, B]
    localfeeds.set_membership(A, 'Alpha', {news})
    assert localfeeds.channel_ids(music) == [B]
    localfeeds.rename(news, 'Headlines')
    localfeeds.delete(music)
    assert [(f['name'], [c['id'] for c in f['channels']]) for f in localfeeds.feeds()] == [('Headlines', [A])]


def test_feeds_made_in_the_same_moment_get_their_own_ids():
    assert localfeeds.create('one', now=5) != localfeeds.create('two', now=5)


def test_with_no_feeds_yet_local_feeds_makes_one_for_the_channel(monkeypatch):
    dialogs(monkeypatch, names=['Music'])
    assert router.choose_feeds(A, 'Alpha')
    feed = localfeeds.feeds()[0]
    assert feed['name'] == 'Music' and feed['channels'] == [{'id': A, 'title': 'Alpha'}]


def test_local_feeds_ticks_the_channels_feeds_and_puts_it_in_those_picked(monkeypatch):
    music, news = localfeeds.create('Music', now=1), localfeeds.create('News', now=2)
    localfeeds.set_membership(A, 'Alpha', {music})
    offered = dialogs(monkeypatch, picked=[1])
    assert router.choose_feeds(A, 'Alpha')
    assert offered == [(['Music', 'News', 'str30421'], [0])]
    assert localfeeds.containing(A) == {news}


def test_local_feeds_new_feed_makes_one_with_the_channel_in_it(monkeypatch):
    localfeeds.create('Music', now=1)
    dialogs(monkeypatch, names=['Talks'], picked=[1])
    assert router.choose_feeds(A, 'Alpha')
    talks = next(f for f in localfeeds.feeds() if f['name'] == 'Talks')
    assert localfeeds.containing(A) == {talks['id']}


def test_cancelling_or_changing_nothing_leaves_the_feeds(monkeypatch):
    music = localfeeds.create('Music', now=1)
    localfeeds.set_membership(A, 'Alpha', {music})
    dialogs(monkeypatch, picked=None)
    assert not router.choose_feeds(A, 'Alpha')
    dialogs(monkeypatch, picked=[0])
    assert not router.choose_feeds(A, 'Alpha')
    dialogs(monkeypatch, names=['  '])
    assert router.new_feed() is None


def test_rename_and_delete_ask_first(monkeypatch):
    music = localfeeds.create('Music', now=1)
    dialogs(monkeypatch, names=['Songs'], confirm=False)
    assert router.rename_feed(music) and localfeeds.get(music)['name'] == 'Songs'
    assert not router.delete_feed(music) and localfeeds.get(music)
    dialogs(monkeypatch, confirm=True)
    assert router.delete_feed(music) and localfeeds.get(music) is None


def test_channel_and_video_menus_offer_local_feeds():
    channel = {'kind': 'channel', 'title': 'Alpha', 'thumb': '', 'target': {'type': 'browse', 'browse_id': A}}
    action = 'RunPlugin(%s)' % router.url_for('local/feeds/channel', id=A, name='Alpha')
    assert ('str30420', action) in router._folder_menu(channel, local=set())
    video = {'kind': 'video', 'title': 'V', 'thumb': '', 'channel': 'Alpha', 'channel_id': A, 'live': False,
             'short': False, 'target': {'type': 'video', 'video_id': 'vvvvvvvvvvv'}, 'upcoming': ''}
    assert ('str30420', action) in router._video_menu(video, 'vvvvvvvvvvv', A, local=set())


def listing(path, query=''):
    xbmcplugin.reset()
    router.Plugin(['plugin://plugin.video.youtube/' + path, '1', query]).dispatch()
    return xbmcplugin.ITEMS


def test_local_subscriptions_lists_the_feeds_with_rename_delete_and_pin(monkeypatch):
    music = localfeeds.create('Music', now=1)
    localfeeds.set_membership(A, 'Alpha', {music})
    items = listing('local/')
    url, li, folder = next(item for item in items if item[1].label == 'Music')
    assert folder and url == router.url_for('local/feeds/show', id=music) and li.tag.getPlot() == 'Alpha'
    assert [label for label, _ in li.context_menu][:3] == ['str30428', 'str30429', 'str30106']


def test_a_feed_lists_its_channels_uploads_newest_first_and_pages_on(monkeypatch):
    music = localfeeds.create('Music', now=1)
    localfeeds.set_membership(A, 'Alpha', {music})
    localfeeds.set_membership(B, 'Beta', {music})
    localfeed.keep({channel_id: localfeed.parse(FEEDS[channel_id]) for channel_id in (A, B)})
    monkeypatch.setattr(localfeed, 'read_channel', lambda channel_id, priority=None: [])
    monkeypatch.setattr(router, 'LOCAL_FEED_PAGE', 2)
    urls = [url for url, _, _ in listing('local/feeds/show/', '?id=' + music)]
    assert [u.split('v=')[1] for u in urls[:2]] == ['a2xxxxxxxxx', 'b1xxxxxxxxx']
    assert urls[2] == router.url_for('local/feeds/show', offset=2, n=2, id=music)


def test_an_empty_feed_says_how_to_add_channels():
    music = localfeeds.create('Music', now=1)
    del xbmcgui.NOTIFICATIONS[:]
    assert listing('local/feeds/show/', '?id=' + music) == []
    assert 'str30427' in str(xbmcgui.NOTIFICATIONS)


def test_a_pinned_feed_is_in_the_main_menu_named_as_it_is_now_until_deleted():
    music = localfeeds.create('Music', now=1)
    pin = {'id': icons.LOCAL_FEED + music, 'title': 'Music', 'feed': music}
    localfeeds.rename(music, 'Songs')
    entry = pages.pinned_entry(pin)
    assert entry['title'] == 'Songs' and entry['target'] == {'type': 'local_feed', 'feed': music}
    localfeeds.delete(music)
    assert pages.pinned_entry(pin) is None


def test_the_service_reads_the_feeds_channels_too():
    music = localfeeds.create('Music', now=1)
    localfeeds.set_membership(C, 'Gamma', {music})

    class NoAccount:
        api = None

    assert allsubs.followed(NoAccount()) == [C]


def test_the_tv_local_screen_opens_a_feed_and_offers_rename_and_delete(monkeypatch):
    from resources.lib.youtube.tv import window
    music = localfeeds.create('Music', now=1)
    win = window.TVWindow()
    tile = next(i for i in win._local_rows()[0].items if i['target']['type'] == 'open_feed')
    assert tile['title'] == 'Music' and tile['target']['feed'] == music
    assert win._local_feed_screen_rows(music)[0].items[0]['title'] == 'str30427'
    localfeeds.set_membership(A, 'Alpha', {music})
    localfeed.keep({A: localfeed.parse(FEEDS[A])})
    monkeypatch.setattr(localfeed, 'read_channel', lambda channel_id, priority=None: [])
    assert [i['id'] for row in win._local_feed_screen_rows(music) for i in row.items] == ['a2xxxxxxxxx',
                                                                                         'a1xxxxxxxxx']
    dialogs(monkeypatch, confirm=True)
    monkeypatch.setattr(xbmcgui.Dialog, 'contextmenu', lambda self, items: 1, raising=False)
    monkeypatch.setattr(win, '_refresh_screen', lambda: None)
    win._feed_menu(music)
    assert localfeeds.get(music) is None
