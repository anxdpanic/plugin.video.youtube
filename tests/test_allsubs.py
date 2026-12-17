import xbmcaddon
import xbmcplugin
from test_localfeed import FEEDS, A, B

from resources.lib.youtube import allsubs, http, icons, localfeed, localsubs, pages, router
from resources.lib.youtube.innertube import InnerTubeError

C = 'UCcccccccccccccccccccccc'


class FakeApi:
    def __init__(self, signed_in=True):
        self._signed_in = signed_in

    def signed_in(self):
        return self._signed_in


class FakePages:
    """What allsubs reads of pages.Pages: its api's sign-in, and the account's channel ids."""

    def __init__(self, ids=(), signed_in=True, error=None):
        self.api = FakeApi(signed_in)
        self.ids = ids
        self.error = error

    def subscribed(self):
        if self.error:
            raise self.error
        return self.ids


def test_merged_channels_are_the_local_ones_then_the_accounts_each_once():
    assert allsubs.merge([A, B], [B, C]) == [A, B, C]


def test_signed_out_or_unread_the_account_adds_none():
    assert allsubs.account_ids(FakePages([C], signed_in=False)) == []
    assert allsubs.account_ids(FakePages(error=InnerTubeError('x'))) == []
    assert allsubs.account_ids(FakePages(error=http.HTTPError(500, '', ''))) == []


def test_the_service_reads_the_accounts_channels_only_while_the_setting_is_on():
    localsubs.add([{'id': A, 'title': 'Alpha'}])
    assert allsubs.followed(FakePages([C])) == [A]
    xbmcaddon.SETTINGS[allsubs.SETTING] = True
    assert allsubs.followed(FakePages([C])) == [A, C]


def test_the_main_menu_has_all_subscriptions_only_while_the_setting_is_on():
    assert icons.ALL_SUBSCRIPTIONS not in [e['id'] for e in pages.add_on_entries()]
    xbmcaddon.SETTINGS[allsubs.SETTING] = True
    assert [e['id'] for e in pages.add_on_entries()] == [icons.LOCAL_SUBSCRIPTIONS, icons.ALL_SUBSCRIPTIONS,
                                                         icons.FAVOURITES]


def merged_listing(monkeypatch, account, query=''):
    monkeypatch.setattr(localfeed, 'read_channel', lambda channel_id, priority=None: [])
    monkeypatch.setattr(router.Plugin, 'subscribed', lambda self: account)
    monkeypatch.setattr(router.InnerTube, 'signed_in', lambda self: True)
    xbmcplugin.reset()
    router.Plugin(['plugin://plugin.video.youtube/subscriptions/all/', '1', query]).dispatch()
    return [url for url, _, _ in xbmcplugin.ITEMS]


def test_all_subscriptions_lists_the_local_and_the_accounts_uploads_newest_first(monkeypatch):
    localsubs.add([{'id': A, 'title': 'Alpha'}])
    localfeed.keep({channel_id: localfeed.parse(FEEDS[channel_id]) for channel_id in (A, B)})
    assert [u.split('v=')[1] for u in merged_listing(monkeypatch, [B])] == ['a2xxxxxxxxx', 'b1xxxxxxxxx',
                                                                          'a1xxxxxxxxx']


def test_all_subscriptions_pages_on_at_its_own_address(monkeypatch):
    localfeed.keep({channel_id: localfeed.parse(FEEDS[channel_id]) for channel_id in (A, B)})
    monkeypatch.setattr(router, 'LOCAL_FEED_PAGE', 2)
    urls = merged_listing(monkeypatch, [A, B])
    assert urls[-1] == router.url_for('subscriptions/all', offset=2, n=2)
    assert [u.split('v=')[1] for u in merged_listing(monkeypatch, [A, B], '?offset=2&n=2')] == ['a1xxxxxxxxx']


def test_the_tv_interface_lists_all_subscriptions_in_rows(monkeypatch):
    from resources.lib.youtube.tv import window
    localsubs.add([{'id': B, 'title': 'Beta'}])
    localfeed.keep({channel_id: localfeed.parse(FEEDS[channel_id]) for channel_id in (A, B)})
    monkeypatch.setattr(localfeed, 'read_channel', lambda channel_id, priority=None: [])
    tv = window.TVWindow()
    monkeypatch.setattr(tv.pages, 'subscribed', lambda: [A])
    monkeypatch.setattr(tv.pages.api, 'signed_in', lambda: True)
    rows = tv._all_feed_rows()
    assert [i['id'] for row in rows for i in row.items] == ['a2xxxxxxxxx', 'b1xxxxxxxxx', 'a1xxxxxxxxx']
