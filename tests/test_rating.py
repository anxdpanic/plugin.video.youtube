import pytest
import xbmc
import xbmcaddon
import xbmcgui

from resources.lib.youtube import history, http, innertube, overlay, parser, rating, router


def like_button(status='INDIFFERENT'):
    """A TV next response's like button, as the TV client sends it (params percent-encoded)."""
    def command(endpoint):
        return {'authDeterminedCommand': {'authenticatedCommand': {'likeEndpoint': endpoint}}}
    target = {'videoId': 'abcdefghijk'}
    return {'contents': {'singleColumnWatchNextResults': {'results': {'results': {'contents': [
        {'itemSectionRenderer': {'contents': [{'likeButtonRenderer': {
            'target': target, 'likeStatus': status,
            'likeCommand': command({'status': 'LIKE', 'target': target, 'likeParams': 'Lk%3D'}),
            'dislikeNavigationEndpoint': command({'status': 'DISLIKE', 'target': target,
                                                  'dislikeParams': 'Dk%3D'}),
        }}]}}]}}}}}


class FakeApi:
    def __init__(self, page, fail=False):
        self.page = page
        self.fail = fail
        self.rated = []

    def next(self, video_id):
        return self.page

    def rate(self, video_id, status, params=None):
        if self.fail:
            raise http.HTTPError(500, b'', 'like/like')
        self.rated.append((video_id, status, params))
        return {}


@pytest.fixture
def signed_in(monkeypatch):
    monkeypatch.setattr(innertube.InnerTube, 'signed_in', staticmethod(lambda: True))


@pytest.fixture
def picks(monkeypatch):
    """Make the dialog pick these list positions in turn; returns the headings and items it showed."""
    shown = []

    def use(*answers):
        pending = list(answers)

        def select(self, heading, items, **kwargs):
            shown.append((heading, items))
            return pending.pop(0)
        monkeypatch.setattr(xbmcgui.Dialog, 'select', select)
        return shown
    return use


def test_like_state_reads_the_rating_and_raw_params():
    assert parser.like_state(like_button()) == {'status': 'INDIFFERENT', 'LIKE': 'Lk=', 'DISLIKE': 'Dk='}
    assert parser.like_state(like_button('LIKE'))['status'] == 'LIKE'
    assert parser.like_state({'contents': {}}) is None


def test_rate_posts_to_the_like_buttons_endpoints(monkeypatch):
    posted = []
    monkeypatch.setattr(innertube.InnerTube, '_post',
                        lambda self, endpoint, body, client, **kw: posted.append((endpoint, body, client['key'])))
    api = innertube.InnerTube()
    api.rate('abcdefghijk', 'LIKE', 'Lk=')
    api.rate('abcdefghijk', 'DISLIKE')
    api.rate('abcdefghijk', 'INDIFFERENT')
    assert posted == [('like/like', {'target': {'videoId': 'abcdefghijk'}, 'params': 'Lk='}, 'tv'),
                      ('like/dislike', {'target': {'videoId': 'abcdefghijk'}}, 'tv'),
                      ('like/removelike', {'target': {'videoId': 'abcdefghijk'}}, 'tv')]


def test_wanted_needs_the_setting_and_a_sign_in(monkeypatch, signed_in):
    assert not rating.wanted()
    xbmcaddon.SETTINGS['rate_after_playback'] = True
    assert rating.wanted()
    monkeypatch.setattr(innertube.InnerTube, 'signed_in', staticmethod(lambda: False))
    assert not rating.wanted()


def test_playlists_are_only_rated_when_asked(monkeypatch, signed_in):
    xbmcaddon.SETTINGS['rate_after_playback'] = True
    monkeypatch.setitem(xbmc.PLAYLIST_SIZE, 'size', 5)
    assert not rating.wanted()
    xbmcaddon.SETTINGS['rate_playlists'] = True
    assert rating.wanted()


def test_an_unrated_video_is_liked_with_the_buttons_params(picks, english):
    english(30244, 30245, 30246, 30247)
    shown = picks(0)
    api = FakeApi(like_button())
    rating.ask('abcdefghijk', api)
    assert shown == [('Rate this video', ['I like this', 'I dislike this'])]
    assert api.rated == [('abcdefghijk', 'LIKE', 'Lk=')]
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'Liked video'


def test_dislike_sends_the_dislike_params(picks):
    picks(1)
    api = FakeApi(like_button())
    rating.ask('abcdefghijk', api)
    assert api.rated == [('abcdefghijk', 'DISLIKE', 'Dk=')]


def test_a_rated_video_is_not_asked_about_again(picks):
    shown = picks(0)
    api = FakeApi(like_button('DISLIKE'))
    rating.ask('abcdefghijk', api)
    assert shown == [] and api.rated == []


def test_cancelling_rates_nothing(picks):
    picks(-1)
    api = FakeApi(like_button())
    rating.ask('abcdefghijk', api)
    assert api.rated == []


def test_a_failed_rating_says_so(picks, english):
    english(30249)
    picks(0)
    rating.ask('abcdefghijk', FakeApi(like_button(), fail=True))
    assert xbmcgui.NOTIFICATIONS[-1][1] == "Couldn't save your rating"


def test_tracker_reports_each_claimed_video_that_stops_once(monkeypatch):
    monkeypatch.setattr(history.threading, 'Thread', lambda target, args, name: type(
        'T', (), {'daemon': False, 'start': lambda self: None})())
    stopped = []
    tracker = history.Tracker(stats=lambda video_id: None, stopped=stopped.append)
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)

    history.publish('abcdefghijk', path, report=False)
    tracker.onAVStarted()
    tracker.onPlayBackEnded()
    tracker.onPlayBackStopped()  # nothing claimed any more
    assert stopped == ['abcdefghijk']

    # The next video of a playlist starting counts as the last one stopping.
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    other = 'http://127.0.0.1:1/mpd/bbbbbbbbbbb.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', other)
    history.publish('bbbbbbbbbbb', other)
    tracker.onAVStarted()
    assert stopped == ['abcdefghijk', 'abcdefghijk']


def test_tracker_skips_history_when_only_rating_asked_for_it(monkeypatch):
    looked_up = []
    monkeypatch.setattr(history.threading, 'Thread', lambda target, args, name: type(
        'T', (), {'daemon': False, 'start': lambda self: target(*args)})())
    tracker = history.Tracker(stats=looked_up.append)
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    history.publish('abcdefghijk', path, report=False)
    tracker.onAVStarted()
    assert looked_up == [] and tracker.playing['video_id'] == 'abcdefghijk'


def rated_button(status):
    """A rated video's like button: the pressed one un-rates (removeLikeParams), the other switches."""
    page = like_button(status)
    button = page['contents']['singleColumnWatchNextResults']['results']['results']['contents'][0][
        'itemSectionRenderer']['contents'][0]['likeButtonRenderer']
    pressed = 'likeCommand' if status == 'LIKE' else 'dislikeNavigationEndpoint'
    button[pressed] = {'authDeterminedCommand': {'authenticatedCommand': {'likeEndpoint': {
        'status': 'INDIFFERENT', 'target': button['target'], 'removeLikeParams': 'Rm%3D'}}}}
    return page


def test_options_change_the_current_rating():
    assert [c[0] for c in rating.options('INDIFFERENT')] == ['LIKE', 'DISLIKE']
    assert [c[0] for c in rating.options('LIKE')] == ['DISLIKE', 'INDIFFERENT']
    assert [c[0] for c in rating.options('DISLIKE')] == ['LIKE', 'INDIFFERENT']


def test_like_state_keeps_the_un_rate_params():
    assert parser.like_state(rated_button('LIKE')) == {'status': 'LIKE', 'INDIFFERENT': 'Rm=', 'DISLIKE': 'Dk='}


def test_menu_offers_switching_or_removing_a_rating(picks, english):
    english(30244, 30245, 30246, 30250, 30251)
    shown = picks(1)
    api = FakeApi(rated_button('LIKE'))
    rating.from_menu('abcdefghijk', api)
    assert shown == [('Rate this video', ['I dislike this', 'Remove rating'])]
    assert api.rated == [('abcdefghijk', 'INDIFFERENT', 'Rm=')]
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'Removed rating'


def playing(video_id):
    """Name the add-on's playing video, as overlay.NowPlaying does; clears the rating shown."""
    window = xbmcgui.Window(10000)
    window.setProperty(overlay.VIDEO_PROPERTY, video_id)
    window.clearProperty(overlay.LIKE_PROPERTY)


def shown_rating():
    return xbmcgui.Window(10000).getProperty(overlay.LIKE_PROPERTY)


def test_like_button_likes_an_unrated_video_at_once(picks, english):
    english(30247)
    shown = picks()
    playing('abcdefghijk')
    api = FakeApi(like_button())
    rating.toggle('abcdefghijk', 'LIKE', api)
    assert shown == []  # no dialog
    assert api.rated == [('abcdefghijk', 'LIKE', 'Lk=')]
    assert shown_rating() == 'LIKE' and xbmcgui.NOTIFICATIONS[-1][1] == 'Liked video'


def test_like_button_on_a_liked_video_takes_the_like_away(english):
    english(30251)
    playing('abcdefghijk')
    api = FakeApi(rated_button('LIKE'))
    rating.toggle('abcdefghijk', 'LIKE', api)
    assert api.rated == [('abcdefghijk', 'INDIFFERENT', 'Rm=')]
    assert shown_rating() == 'INDIFFERENT' and xbmcgui.NOTIFICATIONS[-1][1] == 'Removed rating'


def test_dislike_button_on_a_liked_video_dislikes_it(english):
    english(30248)
    playing('abcdefghijk')
    api = FakeApi(rated_button('LIKE'))
    rating.toggle('abcdefghijk', 'DISLIKE', api)
    assert api.rated == [('abcdefghijk', 'DISLIKE', 'Dk=')] and shown_rating() == 'DISLIKE'


def test_a_rating_youtube_refused_isnt_shown(english):
    english(30249)
    playing('abcdefghijk')
    rating.toggle('abcdefghijk', 'LIKE', FakeApi(like_button(), fail=True))
    assert shown_rating() == '' and xbmcgui.NOTIFICATIONS[-1][1] == "Couldn't save your rating"


def test_rating_another_video_leaves_the_playing_ones_shown():
    playing('zyxwvutsrqp')
    rating.toggle('abcdefghijk', 'LIKE', FakeApi(like_button()))
    assert shown_rating() == ''


def test_the_service_reads_the_playing_videos_rating(monkeypatch, signed_in):
    playing('abcdefghijk')
    monkeypatch.setattr(rating, 'current', lambda api, video_id: {'status': 'DISLIKE'})
    rating._publish_current('abcdefghijk')
    assert shown_rating() == 'DISLIKE'


def test_the_rating_route_with_a_status_is_one_press(monkeypatch):
    calls = []
    monkeypatch.setattr(rating, 'toggle', lambda video_id, status, api: calls.append(('toggle', video_id, status)))
    monkeypatch.setattr(rating, 'from_menu', lambda video_id, api: calls.append(('menu', video_id)))
    for query in ('?v=abcdefghijk&status=like', '?v=abcdefghijk', '?v=abcdefghijk&status=other'):
        router.Plugin(['plugin://plugin.video.youtube/rate/', '1', query]).dispatch()
    assert calls == [('toggle', 'abcdefghijk', 'LIKE'), ('menu', 'abcdefghijk'), ('menu', 'abcdefghijk')]


def test_menu_says_so_when_the_rating_cant_be_read(picks, english):
    english(30252)
    shown = picks(0)
    rating.from_menu('abcdefghijk', FakeApi({'contents': {}}))
    assert shown == [] and xbmcgui.NOTIFICATIONS[-1][1] == "Couldn't read this video's rating"


def test_rate_is_in_the_video_menu_only_when_signed_in():
    from resources.lib.youtube import router
    item = {'upcoming': None, 'live': False, 'short': False, 'channel': 'C'}
    signed_out = router._video_menu(item, 'abcdefghijk', None)
    signed_in = router._video_menu(item, 'abcdefghijk', None, signed_in=True)
    rate = 'RunPlugin(plugin://plugin.video.youtube/rate/?v=abcdefghijk)'
    assert rate not in [action for _, action in signed_out]
    assert rate in [action for _, action in signed_in]


class Playing:
    """A player that reports these playing states in turn, and a monitor that counts its waits."""
    def __init__(self, states, abort=False):
        self.states = list(states)
        self.abort = abort
        self.waits = 0

    def isPlaying(self):  # noqa: N802
        return self.states.pop(0)

    def waitForAbort(self, timeout=0):  # noqa: N802
        self.waits += 1
        return self.abort


def test_waits_until_nothing_has_played_for_a_while():
    # The next video starts after a second's gap, so the count starts again.
    steps = Playing([True, False, True, False, False, False])
    assert rating.wait_until_idle(steps, steps)
    assert steps.waits == 6


def test_stops_waiting_when_kodi_shuts_down():
    steps = Playing([False], abort=True)
    assert not rating.wait_until_idle(steps, steps)


@pytest.mark.parametrize('idle', [True, False])
def test_asks_only_once_nothing_is_playing(monkeypatch, idle):
    asked = []
    monkeypatch.setattr(rating, 'wait_until_idle', lambda: idle)
    monkeypatch.setattr(rating, 'ask', asked.append)
    rating.ask_when_idle('abcdefghijk')
    assert asked == (['abcdefghijk'] if idle else [])
