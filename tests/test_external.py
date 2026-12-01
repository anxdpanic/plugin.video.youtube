import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib.youtube import external, parser, router

VIDEO = 'aaaaaaaaaaa'
MPV = {'name': 'MPV', 'type': 'external', 'playsvideo': True}
VLC = {'name': 'VLC', 'type': 'external', 'playsvideo': True}
INTERNAL = {'name': 'VideoPlayer', 'type': 'video', 'playsvideo': True}  # as Kodi 21 lists its own


def video_item():
    item = parser._item_base('video', 'V', '', {'type': 'video', 'video_id': VIDEO})
    item.update(id=VIDEO, channel='Chan', channel_id='UC' + 'c' * 22)
    return item


def labels(menu):
    return [label for label, _ in menu]


def test_only_external_players_are_offered(monkeypatch):
    monkeypatch.setitem(xbmc.RPC_REPLIES, 'Player.GetPlayers', [INTERNAL, MPV])
    assert external.players() == ['MPV']


def test_one_player_is_used_without_asking_and_several_are_chosen_from(monkeypatch):
    assert external.choose([]) is None
    assert external.choose(['MPV']) == 'MPV'
    monkeypatch.setattr(xbmcgui.Dialog, 'select', lambda self, heading, items, **kwargs: 1)
    assert external.choose(['MPV', 'VLC']) == 'VLC'


def test_the_player_gets_the_youtube_address(monkeypatch):
    monkeypatch.setitem(xbmc.RPC_REPLIES, 'Player.GetPlayers', [INTERNAL, MPV])
    del xbmc.RPC[:]
    router.Plugin(['plugin://plugin.video.youtube/play_external/', '-1', '?v=' + VIDEO]).dispatch()
    assert xbmc.RPC[-1]['method'] == 'Player.Open'
    assert xbmc.RPC[-1]['params'] == {'item': {'file': 'https://www.youtube.com/watch?v=' + VIDEO},
                                      'options': {'playername': 'MPV'}}


def test_the_menu_offers_an_external_player_only_when_kodi_has_one(monkeypatch, english):
    english(30299)
    xbmcaddon.SETTINGS['external_menu'] = True
    item = video_item()
    menu = router._video_menu(item, VIDEO, item['channel_id'], external_player=router.offers_external_player())
    assert 'Play with external player' not in labels(menu)
    monkeypatch.setitem(xbmc.RPC_REPLIES, 'Player.GetPlayers', [INTERNAL, MPV])
    menu = router._video_menu(item, VIDEO, item['channel_id'], external_player=router.offers_external_player())
    assert ('Play with external player',
            'RunPlugin(%s)' % router.url_for('play_external', v=VIDEO)) in menu
    xbmcaddon.SETTINGS['external_menu'] = False
    assert not router.offers_external_player()


def test_an_external_default_player_is_given_the_youtube_address(monkeypatch):
    xbmcaddon.SETTINGS['external_default'] = True
    monkeypatch.setattr(router.InnerTube, 'player', lambda self, video_id: pytest_fail())
    router.Plugin(['plugin://plugin.video.youtube/play/', '1', '?v=' + VIDEO]).dispatch()
    succeeded, li = xbmcplugin.RESOLVED[-1]
    assert succeeded and li.path == 'https://www.youtube.com/watch?v=' + VIDEO


def test_kodis_player_is_offered_only_when_the_default_player_is_external(english):
    english(30307)
    item = video_item()
    xbmcaddon.SETTINGS['external_default'] = False
    menu = router._video_menu(item, VIDEO, item['channel_id'], kodi_player=router.offers_kodi_player())
    assert "Play with Kodi's player" not in labels(menu)
    xbmcaddon.SETTINGS['external_default'] = True
    menu = router._video_menu(item, VIDEO, item['channel_id'], kodi_player=router.offers_kodi_player())
    assert ("Play with Kodi's player", 'RunPlugin(%s)' % router.url_for('play_kodi', v=VIDEO)) in menu


def test_kodis_player_is_given_the_add_ons_own_stream(monkeypatch):
    xbmcaddon.SETTINGS['external_default'] = True
    del xbmc.RPC[:]
    router.Plugin(['plugin://plugin.video.youtube/play_kodi/', '-1', '?v=' + VIDEO]).dispatch()
    assert xbmc.RPC[-1]['method'] == 'Player.Open'
    assert xbmc.RPC[-1]['params'] == {'item': {'file': router.url_for('play', v=VIDEO, kodi=1)},
                                      'options': {'playername': 'VideoPlayer'}}
    asked = []
    monkeypatch.setattr(router.InnerTube, 'player', lambda self, video_id: asked.append(video_id) or {}[0])
    with pytest.raises(KeyError):
        router.Plugin(['plugin://plugin.video.youtube/play/', '1', '?v=%s&kodi=1' % VIDEO]).dispatch()
    assert asked == [VIDEO]


def pytest_fail():
    raise AssertionError('the add-on asked YouTube for streams it does not need')
