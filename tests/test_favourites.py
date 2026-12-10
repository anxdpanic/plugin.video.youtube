import urllib.parse

import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.youtube import favourites, icons, pages, parser, router


def video(video_id, channel_id=''):
    item = parser._item_base('video', 'Video ' + video_id, 'https://i.ytimg.com/vi/%s/hq.jpg' % video_id,
                             {'type': 'video', 'video_id': video_id})
    item.update(id=video_id, channel='Chan', channel_id=channel_id, duration=60)
    return item


def playlist(playlist_id):
    item = parser._item_base('playlist', 'List ' + playlist_id, 'thumb',
                             {'type': 'browse', 'browse_id': 'VL' + playlist_id})
    item.update(id=playlist_id, channel='Chan', channel_id='UCc')
    return item


def test_favourites_are_kept_newest_first_once_each():
    assert favourites.add({'kind': 'video', 'id': 'aaaaaaaaaaa', 'title': 'A'})
    assert favourites.add({'kind': 'channel', 'id': 'UCc', 'title': 'Chan'})
    assert not favourites.add({'kind': 'video', 'id': 'aaaaaaaaaaa', 'title': 'A again'})
    assert [e['id'] for e in favourites.entries()] == ['UCc', 'aaaaaaaaaaa']
    assert favourites.kept_keys() == {('video', 'aaaaaaaaaaa'), ('channel', 'UCc')}
    assert favourites.remove('video', 'aaaaaaaaaaa') and not favourites.remove('video', 'aaaaaaaaaaa')
    assert favourites.kept_keys() == {('channel', 'UCc')}


def test_a_listed_item_becomes_a_favourite_and_back():
    assert router.favourite_of(video('aaaaaaaaaaa'), 'UCfromwatchpage') == {
        'kind': 'video', 'id': 'aaaaaaaaaaa', 'channel': 'Chan', 'channel_id': 'UCfromwatchpage',
        'title': 'Video aaaaaaaaaaa', 'thumb': 'https://i.ytimg.com/vi/aaaaaaaaaaa/hq.jpg'}
    assert router.favourite_of(parser.channel_item('UCc', 'Chan', 'avatar'))['kind'] == 'channel'
    assert router.favourite_of(playlist('PLx'))['id'] == 'PLx'
    assert router.favourite_of(parser._item_base('folder', 'Topic', '', {'type': 'browse', 'browse_id': 'FEx'})) is None
    for item in (video('aaaaaaaaaaa', 'UCc'), parser.channel_item('UCc', 'Chan', 'avatar'), playlist('PLx')):
        again = favourites.as_item(dict(router.favourite_of(item), channel=item['channel'],
                                        channel_id=item['channel_id']))
        assert (again['kind'], router.channel_of(again) or '') == (item['kind'], router.channel_of(item) or '')


def test_menus_offer_add_then_remove():
    entry = router.favourite_of(video('aaaaaaaaaaa'))
    add = router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', None, favourite_keys=set())
    assert ('str30376', router.favourite_entry(entry, False)[1]) in add
    remove = router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', None,
                                favourite_keys={('video', 'aaaaaaaaaaa')})
    assert ('str30377', 'RunPlugin(%s)' % router.url_for('favourites/remove', kind='video', id='aaaaaaaaaaa')) in remove
    folder = router._folder_menu(playlist('PLx'), favourite_keys=set())
    assert any(label == 'str30376' for label, _ in folder)
    assert not [label for label, _ in router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', None)
                if label in ('str30376', 'str30377')]  # no favourites given: no entry


def test_the_menu_setting_can_leave_the_favourites_entry_out():
    menu = router._video_menu(video('aaaaaaaaaaa'), 'aaaaaaaaaaa', None, hidden={'favourite'}, favourite_keys=set())
    assert not [label for label, _ in menu if label == 'str30376']


def run(route, query=''):
    xbmcplugin.reset()
    router.Plugin(['plugin://plugin.video.youtube/' + route, '1', query]).dispatch()
    return xbmcplugin.ITEMS


def test_adding_from_a_menu_keeps_it_and_says_so(monkeypatch):
    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    del xbmcgui.NOTIFICATIONS[:]
    query = urllib.parse.urlsplit(router.favourite_entry(router.favourite_of(video('aaaaaaaaaaa', 'UCc')), False)[1]
                                  [len('RunPlugin('):-1]).query
    router.Plugin(['plugin://plugin.video.youtube/favourites/add', '-1', '?' + query]).dispatch()
    assert favourites.entries()[0]['id'] == 'aaaaaaaaaaa' and favourites.entries()[0]['channel_id'] == 'UCc'
    assert 'str30380' in str(xbmcgui.NOTIFICATIONS) and builtins == ['Container.Refresh']
    router.Plugin(['plugin://plugin.video.youtube/favourites/remove', '-1', '?kind=video&id=aaaaaaaaaaa']).dispatch()
    assert favourites.entries() == []


def test_the_favourites_list_channels_then_playlists_then_videos(monkeypatch):
    for item in (video('aaaaaaaaaaa'), playlist('PLx'), parser.channel_item('UCc', 'Chan', 'avatar')):
        favourites.add(router.favourite_of(item))
    urls = [url for url, _, _ in run('favourites')]
    assert 'id=UCc' in urls[0] and 'id=VLPLx' in urls[1] and 'v=aaaaaaaaaaa' in urls[2]


def test_watched_favourites_stay_with_hide_watched():
    assert icons.FAVOURITES in pages.NO_WATCHED_FILTER


def test_no_favourites_says_how_to_add_some():
    del xbmcgui.NOTIFICATIONS[:]
    assert run('favourites') == []
    assert 'str30379' in str(xbmcgui.NOTIFICATIONS)


def test_favourites_are_in_the_main_menu_after_local_subscriptions():
    assert pages.favourites_entry()['target'] == {'type': 'favourites'}
