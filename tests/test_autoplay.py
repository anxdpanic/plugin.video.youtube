"""Auto-play suggested videos (see autoplay)."""
import pytest
import xbmc
import xbmcaddon

from resources.lib.youtube import autoplay, service


def watch_next(*sets):
    """A TV watch-next answer with these autoplay sets: (mode, [video ids])."""
    return {'contents': {'singleColumnWatchNextResults': {'autoplay': {'autoplay': {'sets': [
        {'mode': mode, 'autoplayVideoRenderer': {'autonavEndpointRenderer': {'endpoint': {'watchEndpoint': {
            'videoId': ids[0]}}}}, 'nextVideoRenderer': {'maybeHistoryEndpointRenderer': {'endpoint': {
                'watchEndpoint': {'videoId': ids[-1]}}}}}
        for mode, ids in sets]}}}}}


@pytest.fixture(autouse=True)
def nothing_played_lately():
    del autoplay._recent[:]
    yield
    del autoplay._recent[:]


def test_the_suggestions_are_youtubes_up_next_without_the_repeat_set():
    resp = watch_next(('NORMAL', ['upnextxxxxx', 'nextvideoxx']), ('LOOP_ONE', ['playingxxxx']))
    assert autoplay.up_next_ids(resp) == ['upnextxxxxx', 'nextvideoxx']
    assert autoplay.up_next_ids({}) == []


def test_the_pick_skips_the_video_playing_and_ones_played_lately():
    autoplay.remember('playedxxxxx')
    assert autoplay.pick(['playingxxxx', 'playedxxxxx', 'freshxxxxxx'], 'playingxxxx') == 'freshxxxxxx'
    assert autoplay.pick(['playedxxxxx'], 'playingxxxx') is None


def test_only_the_last_twenty_played_are_remembered():
    for number in range(autoplay.RECENT + 5):
        autoplay.remember('video%06d' % number)
    assert len(autoplay._recent) == autoplay.RECENT and autoplay._recent[-1] == 'video%06d' % (autoplay.RECENT + 4)


class Api:
    def __init__(self, resp):
        self.resp = resp

    def next(self, video_id):
        return self.resp


def test_up_next_names_its_video_from_the_related_tile(monkeypatch):
    resp = watch_next(('NORMAL', ['upnextxxxxx']))
    monkeypatch.setattr(autoplay.parser, 'parse_page', lambda resp: {'shelves': [{'items': [
        {'kind': 'video', 'id': 'upnextxxxxx', 'title': 'Up next', 'thumb': 'https://i.ytimg.com/u.jpg'}]}]})
    video_id, tile = autoplay.up_next('playingxxxx', Api(resp))
    assert video_id == 'upnextxxxxx' and tile['title'] == 'Up next'
    li = autoplay.list_item(video_id, tile)
    assert li.getLabel() == 'Up next' and li.art['thumb'] == 'https://i.ytimg.com/u.jpg'
    plain = autoplay.list_item('upnextxxxxx', None)
    assert plain.getLabel() == 'upnextxxxxx' and plain.art['thumb'].endswith('/upnextxxxxx/mqdefault.jpg')


def recording_playlist(monkeypatch):
    added = []

    class Recording(xbmc.PlayList):
        def add(self, url, listitem=None):
            added.append(url)

        def size(self):
            return 3
    monkeypatch.setattr(xbmc, 'PlayList', Recording)
    return added


@pytest.mark.parametrize('place, queued', [
    ((2, 3), True),    # the playlist's last video: its up-next goes after it
    ((0, 3), False),   # more to come in the playlist
    (None, False),     # played on its own: left to after_ending
])
def test_the_up_next_video_is_queued_only_after_a_playlists_last(monkeypatch, place, queued):
    added = recording_playlist(monkeypatch)
    monkeypatch.setattr(autoplay, 'playlist_place', lambda: place)
    monkeypatch.setattr(autoplay, 'up_next', lambda video_id: ('upnextxxxxx', None))
    autoplay._queue('playingxxxx')
    assert added == (['plugin://plugin.video.youtube/play/?v=upnextxxxxx'] if queued else [])


def test_the_playlist_place_comes_from_kodis_player(monkeypatch):
    replies = {'Player.GetActivePlayers': [{'playerid': 1, 'type': 'video'}],
               'Player.GetProperties': {'playlistid': xbmc.PLAYLIST_VIDEO, 'position': 2}}
    monkeypatch.setattr(autoplay, '_rpc', lambda method, **params: replies[method])
    recording_playlist(monkeypatch)
    assert autoplay.playlist_place() == (2, 3)
    replies['Player.GetProperties'] = {'playlistid': -1, 'position': -1}  # played on its own
    assert autoplay.playlist_place() is None


def test_a_video_played_on_its_own_goes_on_to_its_up_next_once_nothing_follows(monkeypatch):
    added = recording_playlist(monkeypatch)
    played = []
    monkeypatch.setattr(xbmc.Player, 'play', lambda self, item=None, *args, **kwargs: played.append(item),
                        raising=False)
    monkeypatch.setattr(autoplay, 'up_next', lambda video_id: ('upnextxxxxx', None))
    monkeypatch.setattr(autoplay.related, 'nothing_follows', lambda: True)
    autoplay._play_when_quiet('playingxxxx')
    assert added == ['plugin://plugin.video.youtube/play/?v=upnextxxxxx'] and len(played) == 1
    del added[:], played[:]
    monkeypatch.setattr(autoplay.related, 'nothing_follows', lambda: False)  # something else plays
    autoplay._play_when_quiet('playingxxxx')
    assert added == [] and played == []


def test_the_end_of_a_video_goes_to_autoplay_when_it_is_on_else_to_related(monkeypatch):
    seen = []
    monkeypatch.setattr(service.autoplay, 'after_ending', lambda video_id: seen.append('autoplay'))
    monkeypatch.setattr(service.related, 'after_ending', lambda video_id: seen.append('related'))
    for on in (True, False):
        monkeypatch.setitem(xbmcaddon.SETTINGS, autoplay.SETTING, on)
        service._video_ended('playingxxxx')
    assert seen == ['autoplay', 'related']


def test_a_starting_video_is_remembered_and_queued_after_when_wanted(monkeypatch):
    queued = []
    monkeypatch.setattr(service.rating, 'publish_current', lambda video_id: None)
    monkeypatch.setattr(autoplay, '_queue', queued.append)

    class Inline:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(autoplay.threading, 'Thread', Inline)
    monkeypatch.setitem(xbmcaddon.SETTINGS, autoplay.SETTING, True)
    service._video_started('playingxxxx')
    assert queued == ['playingxxxx'] and autoplay._recent == ['playingxxxx']
