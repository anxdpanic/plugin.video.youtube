import json

import pytest

from resources.lib.youtube import http, innertube


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(innertube, 'RETRY_DELAY', 0)
    client = innertube.InnerTube()
    client._state['visitor'] = {'data': 'VISITOR', 'ts': 9e12}
    return client


def responses(monkeypatch, *results):
    """Make http.request_json return/raise each result in turn; returns the list of calls."""
    calls = []
    pending = list(results)

    def request_json(url, data=None, headers=None, **kwargs):
        calls.append(url.split('/v1/')[1].split('?')[0])
        result = pending.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(http, 'request_json', request_json)
    return calls


def test_transient_failure_is_retried_once(api, monkeypatch):
    calls = responses(monkeypatch, http.HTTPError(429), {'ok': True})
    assert api.browse('FEtopics') == {'ok': True}
    assert calls == ['browse', 'browse']


def test_403_refreshes_visitor_before_retrying(api, monkeypatch):
    calls = responses(monkeypatch, http.HTTPError(403),
                      {'responseContext': {'visitorData': 'NEW'}}, {'ok': True})
    assert api.browse('FEtopics') == {'ok': True}
    assert calls == ['browse', 'guide', 'browse']
    assert api.visitor_data() == 'NEW'


def test_second_failure_gives_up_with_status(api, monkeypatch):
    responses(monkeypatch, http.HTTPError(503), http.HTTPError(503))
    with pytest.raises(innertube.InnerTubeError) as err:
        api.browse('FEtopics')
    assert err.value.status == 503


def test_bad_request_is_not_retried(api, monkeypatch):
    calls = responses(monkeypatch, http.HTTPError(400, b'{"error": {"message": "invalid argument"}}'))
    with pytest.raises(innertube.InnerTubeError, match='invalid argument'):
        api.browse('VLRDx')
    assert calls == ['browse']


def test_retry_stays_on_the_apps_api_host(api, monkeypatch):
    hosts = []

    def request_json(url, data=None, headers=None, **kwargs):
        hosts.append(url.split('/youtubei/')[0])
        if len(hosts) == 1:
            raise http.HTTPError(503)
        return {'ok': True}

    monkeypatch.setattr(http, 'request_json', request_json)
    assert api.watch_page('abcdefghijk') == {'ok': True}
    assert hosts == ['https://youtubei.googleapis.com'] * 2


def test_401_refreshes_the_token_and_retries(api, monkeypatch):
    from resources.lib.youtube import auth
    refreshed = []
    monkeypatch.setattr(auth, 'access_token', lambda force_refresh=False: refreshed.append(force_refresh) or 'TOKEN')
    calls = responses(monkeypatch, http.HTTPError(401), {'ok': True})
    assert api.browse('FEtopics') == {'ok': True}
    assert calls == ['browse', 'browse']
    assert True in refreshed


def test_blocked_request_is_not_retried(api, monkeypatch):
    calls = responses(monkeypatch, http.HTTPError(429, blocked=True))
    with pytest.raises(innertube.InnerTubeError) as err:
        api.browse('FEtopics')
    assert err.value.blocked and calls == ['browse']


BOT_CHECK = {'playabilityStatus': {'status': 'LOGIN_REQUIRED', 'reason': "Sign in to confirm you're not a bot"}}
PLAYABLE = {'playabilityStatus': {'status': 'OK'},
            'streamingData': {'adaptiveFormats': [{'itag': 137, 'url': 'https://example/v'}]}}


def player_hosts(monkeypatch, *results):
    """Answer player requests with each result in turn; returns the hosts they went to."""
    hosts = []
    pending = list(results)

    def request_json(url, data=None, headers=None, **kwargs):
        hosts.append(url.split('/youtubei/')[0])
        return pending.pop(0)

    monkeypatch.setattr(http, 'request_json', request_json)
    return hosts


def test_bot_check_asks_the_apps_host_again(api, monkeypatch):
    hosts = player_hosts(monkeypatch, BOT_CHECK, PLAYABLE)
    resp, client = api.player('abcdefghijk')
    assert resp is PLAYABLE and client is innertube.PLAYER_CLIENTS[0]
    assert hosts == ['https://www.youtube.com', 'https://youtubei.googleapis.com']


def test_after_a_bot_check_the_other_clients_use_the_apps_host(api, monkeypatch):
    hosts = player_hosts(monkeypatch, BOT_CHECK, BOT_CHECK, PLAYABLE)
    resp, client = api.player('abcdefghijk')
    assert client is innertube.PLAYER_CLIENTS[1]
    assert hosts[1:] == ['https://youtubei.googleapis.com'] * 2


def test_bot_check_everywhere_is_reported_as_one(api, monkeypatch):
    hosts = player_hosts(monkeypatch, *[BOT_CHECK] * (len(innertube.PLAYER_CLIENTS) + 1))
    with pytest.raises(innertube.InnerTubeError) as err:
        api.player('abcdefghijk')
    assert err.value.bot_check and err.value.status is None
    assert len(hosts) == len(innertube.PLAYER_CLIENTS) + 1  # no visitor refreshes in between


def test_other_unplayable_reasons_are_not_bot_checks(api, monkeypatch):
    gone = {'playabilityStatus': {'status': 'ERROR', 'reason': 'Video unavailable'}}
    hosts = player_hosts(monkeypatch, *[gone] * len(innertube.PLAYER_CLIENTS))
    with pytest.raises(innertube.InnerTubeError, match='Video unavailable') as err:
        api.player('abcdefghijk')
    assert not err.value.bot_check
    assert set(hosts) == {'https://www.youtube.com'}


def test_members_only_videos_are_recognised_in_other_languages(api, monkeypatch):
    members = {'playabilityStatus': {'status': 'UNPLAYABLE', 'reason': 'Rejoignez cette chaîne pour accéder à des '
                                     'contenus réservés aux membres, comme cette vidéo.'}}
    player_hosts(monkeypatch, *[members] * len(innertube.PLAYER_CLIENTS))
    with pytest.raises(innertube.InnerTubeError) as err:
        api.player('abcdefghijk')
    assert err.value.members_only and not err.value.bot_check


def test_other_unplayable_videos_are_not_members_only(api, monkeypatch):
    private = {'playabilityStatus': {'status': 'UNPLAYABLE', 'reason': 'This video is private'}}
    player_hosts(monkeypatch, *[private] * len(innertube.PLAYER_CLIENTS))
    with pytest.raises(innertube.InnerTubeError) as err:
        api.player('abcdefghijk')
    assert not err.value.members_only


def test_history_player_request_carries_the_tv_players_timestamp(api, monkeypatch):
    """YouTube refuses some accounts' TV player requests without it ("The page needs to be reloaded.")."""
    sent = []
    monkeypatch.setattr(innertube.sts, 'tv_signature_timestamp', lambda ua: 20788001)
    monkeypatch.setattr(innertube.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (endpoint, body, client['key'])) or {})
    api.player_tracking('abcdefghijk')
    assert sent == [('player', {'videoId': 'abcdefghijk', 'contentCheckOk': True, 'racyCheckOk': True,
                                'playbackContext': {'contentPlaybackContext': {'signatureTimestamp': 20788001}}},
                     'tv_history')]


def test_tv_player_request_is_signed_in_with_the_tv_players_timestamp(api, monkeypatch):
    sent = []
    player = 'https://www.youtube.com/s/player/b6fad11a/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js'
    monkeypatch.setattr(innertube.sts, 'tv_player', lambda ua, priority=None: (player, 20795001))
    monkeypatch.setattr(innertube.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (endpoint, body, client['key'], kw.get('use_auth'))) or {'ok': 1})
    assert api.player_tv('abcdefghijk') == ({'ok': 1}, player)
    [(endpoint, body, key, use_auth)] = sent
    assert (endpoint, key, use_auth) == ('player', 'tv', True)
    assert body['videoId'] == 'abcdefghijk'
    assert body['playbackContext']['contentPlaybackContext']['signatureTimestamp'] == 20795001
    assert 'reloadPlaybackContext' not in body['playbackContext']


def test_a_tv_reload_asks_the_tv_player_with_the_servers_token(api, monkeypatch):
    sent = []
    monkeypatch.setattr(innertube.sts, 'tv_player', lambda ua, priority=None: ('https://x/player.js', 20795001))
    monkeypatch.setattr(innertube.InnerTube, '_post', lambda self, endpoint, body, client, **kw: sent.append(
        (body, client['key'])) or {'fresh': 1})
    assert api.player_reload('abcdefghijk', 'tv', 'TOKEN') == {'fresh': 1}
    [(body, key)] = sent
    assert key == 'tv'
    assert body['playbackContext']['reloadPlaybackContext'] == {'reloadPlaybackParams': {'token': 'TOKEN'}}


def test_tv_player_request_goes_without_a_timestamp_it_couldnt_read():
    body = innertube.tv_player_body('abcdefghijk', None)
    assert 'signatureTimestamp' not in body['playbackContext']['contentPlaybackContext']


def test_history_player_request_goes_without_a_timestamp_it_couldnt_read():
    assert innertube.tracking_body('abcdefghijk', None) == {'videoId': 'abcdefghijk', 'contentCheckOk': True,
                                                            'racyCheckOk': True}


def test_the_selected_identitys_handle_is_read_from_the_account_switcher():
    def account(name, handle, selected, has_channel=True):
        return {'accountItem': {'accountName': {'simpleText': name}, 'channelHandle': {'simpleText': handle},
                                'isSelected': selected, 'hasChannel': has_channel}}
    resp = {'contents': [account('Person', '@person', False), account('Brand', '@brand', True)]}
    assert innertube.selected_channel_handle(resp) == '@brand'
    assert innertube.selected_channel_handle({'contents': [account('Brand', '@brand', True, False)]}) is None
    assert innertube.selected_channel_handle({'contents': [account('Person', '@person', False)]}) is None


def test_a_handle_resolves_to_its_channel(api, monkeypatch):
    sent = []

    def request_json(url, data=None, headers=None, **kwargs):
        sent.append((url, data, headers))
        return {'endpoint': {'browseEndpoint': {'browseId': 'UCbrandxxxxxxxxxxxxxxxxx'}}}
    monkeypatch.setattr(http, 'request_json', request_json)
    assert api.resolve_channel('@brand') == 'UCbrandxxxxxxxxxxxxxxxxx'
    url, data, headers = sent[0]
    assert url.endswith('navigation/resolve_url?prettyPrint=false') and b'https://www.youtube.com/@brand' in data
    assert 'Authorization' not in headers
    monkeypatch.setattr(http, 'request_json', lambda url, **kwargs: {'endpoint': {'urlEndpoint': {}}})
    assert api.resolve_channel('@nobody') is None


def test_visionos_plays_nothing_but_still_reads_the_small_pages(api, monkeypatch):
    """YouTube refused the visionOS client's audio streams after their first megabyte (2026-12-16), so every video
    played from it stalled a few seconds in; its watch page and channel About tab are still the small ones."""
    assert [client['key'] for client in innertube.PLAYER_CLIENTS] == ['ios', 'android']
    asked = []

    def request_json(url, data=None, headers=None, **kwargs):
        asked.append(json.loads(data)['context']['client']['clientName'])
        return {}
    monkeypatch.setattr(http, 'request_json', request_json)
    api.watch_page('abcdefghijk')
    api.channel_about('UCabcdefghijklmnopqrstuv')
    assert asked[-2:] == ['VISIONOS', 'VISIONOS']


def test_player_as_asks_only_that_client(api, monkeypatch):
    hosts = player_hosts(monkeypatch, PLAYABLE)
    resp, client = api.player_as('abcdefghijk', 'android')
    assert resp is PLAYABLE and client['key'] == 'android' and len(hosts) == 1
    player_hosts(monkeypatch, BOT_CHECK)
    assert api.player_as('abcdefghijk', 'android')[0] is None
    assert api.player_as('abcdefghijk', 'nothing') == (None, None)
