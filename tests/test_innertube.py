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


def test_the_android_client_is_asked_first_and_plays_without_the_others(api, monkeypatch):
    """It's the only one that plays every kind of video and live stream signed out (probed 2026-12-25), where visionOS
    first took a second request for videos made for kids, live streams and SABR."""
    hosts = player_hosts(monkeypatch, PLAYABLE)
    assert api.player('abcdefghijk') == (PLAYABLE, innertube.ANDROID) and len(hosts) == 1
    assert [client['key'] for client in innertube.PLAYER_CLIENTS] == ['android', 'visionos', 'ios']


def test_the_watch_page_stays_the_visionos_clients(api, monkeypatch):
    """Its watch page has the description in a small answer, whichever client plays."""
    asked = []
    monkeypatch.setattr(api, '_post', lambda endpoint, body, client, **kw: asked.append((endpoint, client['key'])))
    api.watch_page('abcdefghijk')
    api.channel_about('UCabc')
    assert asked == [('next', 'visionos'), ('browse', 'visionos')]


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


def with_audio(url):
    """A playable response whose best audio format, 5 MB long, is at `url`."""
    return {'playabilityStatus': {'status': 'OK'}, 'streamingData': {'adaptiveFormats': [
        {'itag': 137, 'url': 'https://example/v', 'mimeType': 'video/mp4', 'contentLength': '9000000'},
        {'itag': 140, 'url': url + '-low', 'mimeType': 'audio/mp4', 'bitrate': 128000, 'contentLength': '5000000'},
        {'itag': 251, 'url': url, 'mimeType': 'audio/webm', 'bitrate': 160000, 'contentLength': '5000000'}]}}


def streams(monkeypatch, refused):
    """Answer stream reads: HTTP 403 for addresses in `refused`, else 206. Returns [(address, range)] read."""
    read = []

    def request(url, headers=None, **kwargs):
        read.append((url, headers['Range']))
        if url in refused:
            raise http.HTTPError(403, b'', url)
        return 206, b'..'
    monkeypatch.setattr(http, 'request', request)
    return read


def renewals(api, monkeypatch):
    """The visitor id renewals asked for (every request also looks the visitor id up, without renewing)."""
    renewed = []
    monkeypatch.setattr(api, 'visitor_data', lambda refresh=False: (renewed.append(True) if refresh else None)
                        or 'VISITOR')
    return renewed


def test_a_clients_streams_are_tried_with_two_bytes_of_its_best_audio_a_megabyte_in(api, monkeypatch):
    read = streams(monkeypatch, refused=())
    player_hosts(monkeypatch, with_audio('https://gv/a'))
    resp, client = api.player('abcdefghijk')
    assert client is innertube.PLAYER_CLIENTS[0]
    assert read == [('https://gv/a', 'bytes=1048576-1048577')]


def test_refused_streams_are_asked_for_again_with_a_new_visitor_id(api, monkeypatch):
    """2026-12-16: YouTube refused visionOS's audio for a visitor id kept two days; a fresh one read through."""
    read = streams(monkeypatch, refused={'https://gv/old'})
    renewed = renewals(api, monkeypatch)
    player_hosts(monkeypatch, with_audio('https://gv/old'), with_audio('https://gv/new'))
    resp, client = api.player('abcdefghijk')
    assert client is innertube.PLAYER_CLIENTS[0] and renewed == [True]
    assert [url for url, _ in read] == ['https://gv/old', 'https://gv/new']


def test_streams_still_refused_go_on_to_the_next_client_without_renewing_again(api, monkeypatch):
    streams(monkeypatch, refused={'https://gv/old', 'https://gv/again'})
    renewed = renewals(api, monkeypatch)
    player_hosts(monkeypatch, with_audio('https://gv/old'), with_audio('https://gv/again'), with_audio('https://gv/ios'))
    resp, client = api.player('abcdefghijk')
    assert client is innertube.PLAYER_CLIENTS[1] and renewed == [True]


def test_nothing_to_try_or_no_answer_never_holds_a_play_back(api, monkeypatch):
    def offline(url, **kwargs):
        raise http.HTTPError(0, b'', url)
    monkeypatch.setattr(http, 'request', offline)
    assert not innertube.streams_refused(with_audio('https://gv/a'), innertube.PLAYER_CLIENTS[0])
    live = {'streamingData': {'hlsManifestUrl': 'https://m/x.m3u8', 'adaptiveFormats': [
        {'itag': 140, 'url': 'https://gv/live', 'mimeType': 'audio/mp4'}]}}  # no contentLength
    assert not innertube.streams_refused(live, innertube.PLAYER_CLIENTS[0])
    assert not innertube.streams_refused(PLAYABLE, innertube.PLAYER_CLIENTS[0])  # no audio format


def test_a_short_audio_stream_is_tried_at_its_end():
    short = with_audio('https://gv/a')
    short['streamingData']['adaptiveFormats'][2]['contentLength'] = '1000'
    read = []

    def request(url, headers=None, **kwargs):
        read.append(headers['Range'])
        return 206, b'..'
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http, 'request', request)
        innertube.streams_refused(short, innertube.PLAYER_CLIENTS[0])
    assert read == ['bytes=998-999']


def test_player_as_asks_only_that_client(api, monkeypatch):
    hosts = player_hosts(monkeypatch, PLAYABLE)
    resp, client = api.player_as('abcdefghijk', 'android')
    assert resp is PLAYABLE and client['key'] == 'android' and len(hosts) == 1
    player_hosts(monkeypatch, BOT_CHECK)
    assert api.player_as('abcdefghijk', 'android')[0] is None
    assert api.player_as('abcdefghijk', 'nothing') == (None, None)
