# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""InnerTube API access.

Browsing (guide, browse, search, next) uses the TVHTML5 client, the same client youtube.com/tv
uses, so menus and shelves match the TV app. The TVHTML5 player needs the player JavaScript to
decipher stream URLs, so streams come from clients that return direct URLs.
"""
import base64
import json
import random
import string
import time

from . import auth, http, kodi, sts
from .parser import text, walk_dicts

API = 'https://www.youtube.com/youtubei/v1/'
# The same API as the mobile apps reach it. Tested 2026-11-21: 2 x 40 watch page requests at once, all
# answered in about 3 s each, where www.youtube.com answers bursts with its automated-queries page.
APPS_API = 'https://youtubei.googleapis.com/youtubei/v1/'
# InnerTube "params" values are base64 (URL-safe) protobuf messages that the apps build themselves.
# Decoded field by field (field number: value):
# A channel's About tab: 2: "about" (the tab's name) and 110: {1: {2: {}}}, which the app sends with it.
ABOUT_PARAMS = 'EgVhYm91dPIGBAoCEgA='
# A channel's search tab, as the mobile site sends it with the query: 2: "search" and 110: {1: {11: {}}}.
CHANNEL_SEARCH_PARAMS = 'EgZzZWFyY2jyBgQKAloA'
# The Shorts feed with no seed video, as the TV app's Shorts button opens it: 1: 15.
SHORTS_PARAMS = 'CA8='
# Player requests from IOS and ANDROID: 59: 1. Those clients were probed with it on 2026-11-19 and
# returned direct, non-ciphered adaptive URLs; re-probe without it before dropping it.
PLAYER_PARAMS = '2AMB'

TV = {
    'key': 'tv',
    'id': 7,
    'context': {'clientName': 'TVHTML5', 'clientVersion': '7.20260707.07.00',
                'platform': 'TV', 'clientFormFactor': 'UNKNOWN_FORM_FACTOR'},
    'ua': 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/25.lts.30.1034943-gold (unlike Gecko), '
          'Unknown_TV_Unknown_0/Unknown (Unknown, Unknown)',
    'referer': 'https://www.youtube.com/tv',
}

# Only for the history's stats addresses (player_tracking): on 2026-11-29 TV's own player request answered
# UNPLAYABLE ("The page needs to be reloaded."), without them, while the same request as an older TV app on a
# Samsung TV answered OK with them. yt-dlp's tv_samsung client uses the same identity.
TV_HISTORY = dict(TV, key='tv_history',
                  context=dict(TV['context'], clientVersion='5.20260707', deviceMake='Samsung', deviceModel='UKS9800',
                               osName='Tizen', osVersion='2.4.0'),
                  ua='Mozilla/5.0 (SMART-TV; Linux; Tizen 2.4.0) AppleWebKit/538.1 (KHTML, like Gecko) '
                     'Version/2.4.0 TV Safari/538.1')

# Only for a video's upload date: the mobile web player's microformat has it exactly (publishDate), even for
# videos it won't play, where the watch page only says "3 months ago" in the viewer's language. About 10 KB.
MWEB = {
    'key': 'mweb',
    'id': 2,
    'context': {'clientName': 'MWEB', 'clientVersion': '2.20251120.01.00'},
    'ua': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) '
          'Version/18.5 Mobile/15E148 Safari/604.1',
}
# The desktop site, for a live stream's chat only: no other client's watch page carries it (see livechat.py).
WEB = {
    'key': 'web',
    'id': 1,
    'context': {'clientName': 'WEB', 'clientVersion': '2.20251201.01.00'},
    'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 '
          'Safari/537.36',
}

ANDROID = {
    'key': 'android',
    'id': 3,
    'context': {'clientName': 'ANDROID', 'clientVersion': '20.10.38', 'androidSdkVersion': 32,
                'osName': 'Android', 'osVersion': '15'},
    'ua': 'com.google.android.youtube/20.10.38 (Linux; U; Android 15) gzip',
    'params': PLAYER_PARAMS,
}
# Also asked for the watch page and a channel's About tab (see watch_page and channel_about).
VISIONOS = {
    'key': 'visionos',
    'id': 101,
    'context': {'clientName': 'VISIONOS', 'clientVersion': '1.02', 'deviceMake': 'Apple',
                'deviceModel': 'RealityDevice17,1', 'osName': 'visionOS',
                'osVersion': '26.5.23O471'},
    'ua': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 '
          '(KHTML, like Gecko) Version/26.0 Safari/605.1.15',
}
IOS = {
    'key': 'ios',
    'id': 5,
    'context': {'clientName': 'IOS', 'clientVersion': '20.20.7', 'deviceMake': 'Apple',
                'deviceModel': 'iPhone16,2', 'osName': 'iPhone', 'osVersion': '18.5.0.22F76'},
    'ua': 'com.google.ios.youtube/20.20.7 (iPhone16,2; U; CPU iOS 18_5_0 like Mac OS X;)',
    'params': PLAYER_PARAMS,
}
# Player clients tried in order. Each returns direct, non-ciphered adaptive URLs (up to 2160p VP9/AV1) and HLS for
# live streams. Android comes first: of 35 clients and versions tried on 2026-12-25, it was the only one that
# played every kind of video and live stream signed out, over DASH, HLS and SABR alike, and the only one of these
# with 5.1 sound. The others stand in when it's refused: visionOS has no videos made for kids, and neither plays
# live streams over SABR or puts a live stream's sound in its video segments (see router.MUXED_LIVE_CLIENT).
PLAYER_CLIENTS = [ANDROID, VISIONOS, IOS]

# The endpoint the TV app's like button posts to, by the likeStatus it asks for.
WATCH_LATER = 'WL'  # the signed-in account's Watch later playlist
RATE_ENDPOINTS = {'LIKE': 'like/like', 'DISLIKE': 'like/dislike', 'INDIFFERENT': 'like/removelike'}

VISITOR_TTL = 86400 * 3
CPN_CHARS = string.ascii_letters + string.digits + '-_'
RETRY_STATUSES = (0, 403, 429, 500, 502, 503, 504)
RETRY_DELAY = 1.5
# "Members" in the members-only reason: English, French, Spanish, Portuguese, Italian, German, Dutch, Polish.
MEMBER_WORDS = ('member', 'membre', 'miembro', 'membro', 'membri', 'mitglied', 'leden', 'członk')


class InnerTubeError(Exception):
    """status is the HTTP status (0 when YouTube couldn't be reached, None when not an HTTP failure).
    bot_check is set when YouTube refused the streams with its "confirm you're not a bot" check, members_only when
    the video is for a channel's members."""

    def __init__(self, message, status=None, blocked=False, bot_check=False, members_only=False):
        Exception.__init__(self, message)
        self.status = status
        self.blocked = blocked
        self.bot_check = bot_check
        self.members_only = members_only


def _client_headers(client):
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': client['ua'],
        'Origin': 'https://www.youtube.com',
        'X-YouTube-Client-Name': str(client['id']),
        'X-YouTube-Client-Version': client['context']['clientVersion'],
    }
    if client.get('referer'):
        headers['Referer'] = client['referer']
    return headers


def _access_token():
    """The signed-in account's token, or None when signed out or the sign-in lapsed."""
    try:
        return auth.access_token()
    except auth.AuthError:
        return None


def _payload(body, context_client):
    payload = dict(body)
    payload['context'] = {'client': context_client, 'user': {'lockedSafetyMode': False},
                          'request': {'useSsl': True}}
    return json.dumps(payload).encode('utf-8')


def _api_error(exc):
    """An InnerTubeError carrying YouTube's own message for a failed request."""
    if exc.blocked:
        return InnerTubeError('YouTube is holding requests back', exc.status, blocked=True)
    return InnerTubeError(exc.json().get('error', {}).get('message') or str(exc), exc.status)


def _youtube_language(hl, gl):
    """YouTube's name for the language: plain 'es' is the Spanish of Spain, and it has a Latin American one."""
    return 'es-419' if hl == 'es' and gl != 'ES' else hl


class InnerTube:
    def __init__(self, priority=http.FOREGROUND):
        """priority: http.BACKGROUND for work nobody is waiting on (banners, history), which the request
        broker runs after what's on screen and drops while YouTube is holding requests back."""
        self.priority = priority
        self.hl, self.gl = kodi.language()
        self._state = kodi.load_json('state.json', {})

    def visitor_data(self, refresh=False):
        visitor = self._state.get('visitor')
        if not refresh and visitor and time.time() - visitor.get('ts', 0) < VISITOR_TTL:
            return visitor['data']
        resp = self._post('guide', {}, TV, use_auth=False, visitor=False)
        data = resp.get('responseContext', {}).get('visitorData')
        if data:
            self._state = kodi.load_json('state.json', {})
            self._state['visitor'] = {'data': data, 'ts': time.time()}
            kodi.save_json('state.json', self._state)
        return data

    @staticmethod
    def signed_in():
        return auth.active_account()[0] is not None

    def _post(self, endpoint, body, client, use_auth=True, visitor=True, retry=True, api=API):
        headers = _client_headers(client)
        context_client = dict(client['context'], hl=_youtube_language(self.hl, self.gl), gl=self.gl,
                              userAgent=client['ua'])
        if visitor:
            self._add_visitor(headers, context_client)
        token = _access_token() if use_auth else None
        if token:
            headers['Authorization'] = 'Bearer ' + token
        kodi.log('POST %s (%s%s, %s-%s)' % (endpoint, client['key'], ', auth' if token else '',
                                             context_client['hl'], context_client['gl']))
        try:
            return http.request_json(api + endpoint + '?prettyPrint=false', data=_payload(body, context_client),
                                     headers=headers, priority=self.priority)
        except http.HTTPError as exc:
            if not (retry and self._recover(exc, endpoint, bool(token), visitor)):
                raise _api_error(exc) from exc
        return self._post(endpoint, body, client, use_auth, visitor, retry=False, api=api)

    def _add_visitor(self, headers, context_client):
        visitor_data = self.visitor_data()
        if visitor_data:
            context_client['visitorData'] = visitor_data
            headers['X-Goog-Visitor-Id'] = visitor_data

    def _recover(self, exc, endpoint, authed, visitor):
        """Get ready to send a failed request once more; False when that wouldn't help."""
        if exc.blocked:
            return False  # Google's automated-queries page: the broker already waited out a hold and tried again.
        if exc.status == 401 and authed:
            auth.access_token(force_refresh=True)
            return True
        if exc.status not in RETRY_STATUSES:
            return False
        # Google turns some requests away briefly (403/429, the odd 5xx or dropped connection);
        # the same request usually succeeds a moment later. A 403 can also mean the visitor
        # id went stale, so fetch a fresh one first.
        kodi.log('HTTP %s on %s, retrying once' % (exc.status, endpoint))
        time.sleep(RETRY_DELAY)
        if exc.status == 403 and visitor:
            try:
                self.visitor_data(refresh=True)
            except InnerTubeError:
                pass
        return True

    def guide(self):
        return self._post('guide', {}, TV)

    def browse(self, browse_id=None, params=None, continuation=None, api=API):
        body = {}
        if continuation:
            body['continuation'] = continuation
        else:
            body['browseId'] = browse_id
            if params:
                body['params'] = params
        return self._post('browse', body, TV, api=api)

    def search(self, query=None, params=None, continuation=None):
        body = {'continuation': continuation} if continuation else {'query': query}
        if params and not continuation:
            body['params'] = params
        return self._post('search', body, TV)

    def channel_search(self, channel_id=None, query=None, continuation=None):
        """Search one channel's videos. The TV client ignores the query and answers with the channel's usual rows,
        so this asks as the mobile site does, signed out (see parser.parse_channel_search)."""
        if continuation:
            body = {'continuation': continuation}
        else:
            body = {'browseId': channel_id, 'params': CHANNEL_SEARCH_PARAMS, 'query': query}
        return self._post('browse', body, MWEB, use_auth=False)

    def channel_about(self, channel_id):
        """A channel's About tab as the visionOS app gets it: about 15 KB with the channel's banners, where
        the TV client's channel page is 0.4-1 MB."""
        body = {'browseId': channel_id, 'params': ABOUT_PARAMS}
        return self._post('browse', body, VISIONOS, use_auth=False, api=APPS_API)

    def live_chat_page(self, video_id):
        """A live stream's watch page as the desktop site gets it, signed out: the one with its chat's first token
        (see livechat.first_token)."""
        return self._post('next', {'videoId': video_id}, WEB, use_auth=False)

    def live_chat(self, continuation):
        """A live stream's chat messages since `continuation` (see livechat.parse), as the desktop site reads them."""
        return self._post('live_chat/get_live_chat', {'continuation': continuation}, WEB, use_auth=False)

    def watch_page(self, video_id):
        """The watch page as the visionOS app gets it: unlike the TV client's, it carries the description,
        like count and subscribers, in a small response."""
        body = {'videoId': video_id, 'racyCheckOk': True, 'contentCheckOk': True}
        return self._post('next', body, VISIONOS, use_auth=False, api=APPS_API)

    def upload_time(self, video_id):
        """When a video was uploaded, as YouTube writes it ('2026-07-30T06:13:49-07:00'), '' when it doesn't
        say. Sent to the host the apps use, which takes the bursts a listing's descriptions make."""
        resp = self._post('player', {'videoId': video_id}, MWEB, use_auth=False, api=APPS_API)
        micro = resp.get('microformat', {}).get('playerMicroformatRenderer', {})
        return micro.get('publishDate') or micro.get('uploadDate') or ''

    def next(self, video_id=None, playlist_id=None, params=None, continuation=None):
        if continuation:
            body = {'continuation': continuation}
        else:
            body = {'racyCheckOk': True, 'contentCheckOk': True}
            if video_id:
                body['videoId'] = video_id
            if playlist_id:
                body['playlistId'] = playlist_id
            if params:
                body['params'] = params
        return self._post('next', body, TV)

    def rate(self, video_id, status, params=None):
        """Like, dislike or un-rate a video for the signed-in account, as the TV app's like button does.
        `params` is the button's own likeParams/dislikeParams, sent along when known."""
        body = {'target': {'videoId': video_id}}
        if params:
            body['params'] = params
        return self._post(RATE_ENDPOINTS[status], body, TV)

    def subscribe(self, channel_id):
        """Subscribe the signed-in account to a channel, as the TV app's Subscribe button does. The button
        also sends params, but they only record where it was pressed (channel page or watch page)."""
        return self._post('subscription/subscribe', {'channelIds': [channel_id]}, TV)

    def unsubscribe(self, channel_id):
        return self._post('subscription/unsubscribe', {'channelIds': [channel_id]}, TV)

    def add_to_playlist(self, playlist_id, video_id):
        """Add a video to one of the signed-in account's playlists (WATCH_LATER for Watch later)."""
        return self._edit_playlist(playlist_id, {'action': 'ACTION_ADD_VIDEO', 'addedVideoId': video_id})

    def remove_from_playlist(self, playlist_id, video_id):
        return self._edit_playlist(playlist_id, {'action': 'ACTION_REMOVE_VIDEO_BY_VIDEO_ID',
                                                 'removedVideoId': video_id})

    def remove_playlist_entry(self, playlist_id, set_video_id):
        """Take one entry off a playlist by its setVideoId, as the TV app's "Remove from" menu item does
        (the same video can be in a playlist more than once)."""
        return self._edit_playlist(playlist_id, {'action': 'ACTION_REMOVE_VIDEO', 'setVideoId': set_video_id})

    def remove_saved_playlist(self, playlist_id):
        """Take a playlist saved from another channel out of the account's library. The TV sign-in can't
        delete the account's own playlists: YouTube refuses playlist/delete (and playlist/create) from it."""
        return self._post('like/removelike', {'target': {'playlistId': playlist_id}}, TV)

    def playlist_options(self, video_id):
        """The signed-in account's playlists, and which of them hold the video, as the TV app's
        "Save to playlist" dialog lists them."""
        return self._post('playlist/get_add_to_playlist', {'videoIds': [video_id]}, TV)

    def _edit_playlist(self, playlist_id, action):
        return self._post('browse/edit_playlist', {'playlistId': playlist_id, 'actions': [action]}, TV)

    def shorts(self, params=None):
        """The Shorts feed as the TV app's Shorts button opens it: [(video_id, thumb), ...]. `params`
        is the guide entry's own, when it has one."""
        first = self._post('reel/reel_item_watch', {'params': params or SHORTS_PARAMS,
                                                    'inputType': 'REEL_WATCH_INPUT_TYPE_SEEDLESS'}, TV)
        videos = []
        replacement = first.get('replacementEndpoint', {}).get('reelWatchEndpoint', {})
        if replacement.get('videoId'):
            videos.append((replacement['videoId'], _thumb(replacement)))
        token = first.get('sequenceContinuation')
        if token:
            seq = self._post('reel/reel_watch_sequence', {'sequenceParams': token}, TV)
            for entry in seq.get('entries', []):
                endpoint = entry.get('command', {}).get('reelWatchEndpoint', {})
                if endpoint.get('videoId') and all(v[0] != endpoint['videoId'] for v in videos):
                    videos.append((endpoint['videoId'], _thumb(endpoint)))
        return videos

    def account_name(self):
        """Display name of the signed-in account (from the TV account switcher)."""
        try:
            resp = self._post('account/accounts_list', {}, TV)
        except InnerTubeError:
            return None
        names = []
        for node in walk_dicts(resp):
            item = node.get('accountItem') or node.get('accountItemRenderer')
            if isinstance(item, dict):
                name = text(item.get('accountName'))
                handle = text(item.get('channelHandle') or item.get('accountByline'))
                if name:
                    names.append((item.get('isSelected', False), name, handle))
        if not names:
            return None
        names.sort(key=lambda x: not x[0])
        _, name, handle = names[0]
        return '%s (%s)' % (name, handle) if handle and handle != name else name

    def own_channel_handle(self):
        """The signed-in identity's channel handle ('@name'), from the TV account switcher, or None. With a Brand
        Account that's the brand's channel, the identity picked at sign-in."""
        try:
            resp = self._post('account/accounts_list', {}, TV)
        except InnerTubeError:
            return None
        return selected_channel_handle(resp)

    def resolve_channel(self, handle):
        """The channel id (UC...) a channel handle names, or None."""
        browse_id = self._resolve_url('https://www.youtube.com/' + handle).get('browseEndpoint', {}).get('browseId')
        return browse_id if (browse_id or '').startswith('UC') else None

    def clip(self, clip_id):
        """(video id, start seconds, end seconds) of a clip (youtube.com/clip/<id>), or None."""
        watch = self._resolve_url('https://www.youtube.com/clip/' + clip_id).get('watchEndpoint', {})
        times = clip_range(watch.get('params') or '')
        return (watch['videoId'],) + times if watch.get('videoId') and times else None

    def _resolve_url(self, url):
        """The endpoint YouTube resolves one of its web addresses to ({} when it can't), signed out."""
        try:
            return self._post('navigation/resolve_url', {'url': url}, TV, use_auth=False).get('endpoint', {})
        except InnerTubeError:
            return {}

    def player_tracking(self, video_id):
        """A TV player response (TV_HISTORY's) for the signed-in account. Its streams need signature
        solving and go unused, but its stats URLs are the ones YouTube counts towards history."""
        timestamp = sts.tv_signature_timestamp(TV_HISTORY['ua'])
        return self._post('player', tracking_body(video_id, timestamp), TV_HISTORY)

    def player_reload(self, video_id, client_key, token=None):
        """A fresh player response from the player client with this key, or the TV's (see player_tv), for a
        SABR stream's reload (see sabr.py): with the server's reload token when it sent one. None for a key that
        is neither."""
        if client_key == TV['key']:
            return self.player_tv(video_id, token)[0]
        client = next((c for c in PLAYER_CLIENTS if c['key'] == client_key), None)
        if client is None:
            return None
        body = _with_reload_token(_player_body(video_id, new_cpn(), client), token)
        return self._post('player', body, client, use_auth=False)

    def player_as(self, video_id, client_key):
        """(player response, client) from the one player client with this key, signed out as player() asks;
        (None, client) when it has no streams Kodi can play, (None, None) for a key that isn't one."""
        client = next((c for c in PLAYER_CLIENTS if c['key'] == client_key), None)
        if client is None:
            return None, None
        return self._player_on(API, video_id, new_cpn(), client)[0], client

    def player_tv(self, video_id, token=None):
        """The signed-in TV player's response for playing through inputstream.sabr when the app clients refuse
        (see router.Plugin._tv_fallback), and its player script's address. It takes the TV sign-in, so it
        plays what the account may watch — videos and live streams alike, members-only and bot-checked
        streams included; its streams are SABR only, and their address carries n, which inputstream.sabr
        solves with that script. With the server's reload token for a reload. The address is None when the TV
        player can't be read."""
        player_url, timestamp = sts.tv_player(TV['ua'], priority=http.FOREGROUND)
        body = _with_reload_token(tv_player_body(video_id, timestamp), token)
        return self._post('player', body, TV, use_auth=True), player_url

    def player(self, video_id):
        """Returns (player_response, client). Raises InnerTubeError when nothing is playable."""
        cpn = new_cpn()
        api = API
        status = {}
        renewed = False  # the visitor id, once per play (see _readable_on)
        for client in PLAYER_CLIENTS:
            resp, status = self._player_on(api, video_id, cpn, client)
            if resp and not renewed:
                resp, status, renewed = self._readable_on(api, video_id, cpn, client, resp, status)
            if resp:
                return resp, client
            if status.get('status') == 'LOGIN_REQUIRED' and api == API:
                # Usually "Sign in to confirm you're not a bot", which is YouTube judging the
                # connection rather than the request: player requests go out signed out, and
                # signed-out requests from shared or flagged addresses (VPN exits above all) get it
                # from every client. A fresh visitor id doesn't clear it (seen in a VPN user's log,
                # 2026-11-22), and the TV sign-in can't stand in: the other clients reject its token
                # with HTTP 400, and the TV player only offers SABR streams, which only
                # inputstream.sabr plays (see router.Plugin._tv_fallback).
                # What's left is youtubei.googleapis.com, the host the mobile apps use, which has
                # answered bursts www.youtube.com turned away. Whether it also lets a flagged
                # address through is untested, so it's a second chance rather than a cure: ask it
                # again for this client and the rest. Any LOGIN_REQUIRED counts because the reason
                # text is in the viewer's language; for other sign-in walls (age checks) it costs
                # one extra request.
                api = APPS_API
                resp, status = self._player_on(api, video_id, cpn, client)
                if resp:
                    return resp, client
        reason = unplayable_reason(status)
        raise InnerTubeError(reason or 'unplayable', bot_check=_is_bot_check(status),
                             members_only=_is_members_only(status))

    def _readable_on(self, api, video_id, cpn, client, resp, status):
        """(response, status, whether the visitor id was renewed) for a client's response, once its streams have been
        tried (see streams_refused). Refused, the visitor id is renewed and the client asked again; still refused,
        it's (None, a status saying so) for the next client to take over. On 2026-12-16 YouTube refused the visionOS
        client's audio (HTTP 403, after its first megabyte or at once) for a visitor id kept two days, while the
        same video's streams from a fresh one read through: every video stalled a few seconds in, once the sound in
        the buffer ran out."""
        if not streams_refused(resp, client):
            return resp, status, False
        kodi.log('player: %s streams refused, asking again with a new visitor id' % client['key'])
        self.visitor_data(refresh=True)
        resp, status = self._player_on(api, video_id, cpn, client)
        if resp and streams_refused(resp, client):
            kodi.log('player: %s streams still refused' % client['key'])
            return None, {'reason': 'streams refused'}, True
        return resp, status, True

    def _player_on(self, api, video_id, cpn, client):
        """One client's player request. (response, None) when it has streams Kodi can play, else
        (None, its playabilityStatus); a failed request reads as a status whose reason is the error."""
        try:
            resp = self._post('player', _player_body(video_id, cpn, client), client, use_auth=False, api=api)
        except InnerTubeError as exc:
            return None, {'reason': str(exc)}
        status = resp.get('playabilityStatus', {})
        data = resp.get('streamingData', {})
        direct = [f for f in data.get('adaptiveFormats', []) if f.get('url')]
        if status.get('status') == 'OK' and (direct or data.get('hlsManifestUrl')):
            kodi.log('player: %s ok (%d direct formats, hls=%s)'
                     % (client['key'], len(direct), bool(data.get('hlsManifestUrl'))))
            return resp, None
        kodi.log('player: %s gave %s (%s)' % (client['key'], status.get('status'), unplayable_reason(status)))
        return None, status


# Where streams_refused reads: refusals came after the first megabyte or at once, so a byte past it catches both.
TRY_AT = 1 << 20
TRY_TIMEOUT = 8


def streams_refused(resp, client):
    """Whether YouTube refuses a response's streams: two bytes of its best audio format, TRY_AT in (or its last two),
    answered with HTTP 403. Anything else (they read, no format to try, as for a live stream, or no answer at all)
    counts as not refused, so this never holds a play back."""
    fmt = _audio_to_try(resp)
    if fmt is None:
        return False
    length = int(fmt['contentLength'])
    start = min(TRY_AT, max(0, length - 2))
    try:
        http.request(fmt['url'], headers={'User-Agent': client['ua'], 'Range': 'bytes=%d-%d' % (start, start + 1)},
                     timeout=TRY_TIMEOUT)
    except http.HTTPError as exc:
        return exc.status == 403
    return False


def _audio_to_try(resp):
    """The best audio format with an address and a length (live streams' have none), or None."""
    audio = [f for f in resp.get('streamingData', {}).get('adaptiveFormats', [])
             if f.get('url') and f.get('contentLength') and (f.get('mimeType') or '').startswith('audio/')]
    return max(audio, key=lambda f: f.get('bitrate') or 0) if audio else None


def _player_body(video_id, cpn, client):
    body = {
        'videoId': video_id,
        'cpn': cpn,
        'contentCheckOk': True,
        'racyCheckOk': True,
        'playbackContext': {'contentPlaybackContext': {'html5Preference': 'HTML5_PREF_WANTS'}},
    }
    if client.get('params'):
        body['params'] = client['params']
    return body


def unplayable_reason(status):
    """YouTube's reason a player response has no streams, as plain text."""
    subreason = status.get('errorScreen', {}).get('playerErrorMessageRenderer', {}).get('subreason')
    return status.get('reason') or text(subreason) or status.get('status')


def _is_bot_check(status):
    """YouTube's "Sign in to confirm you're not a bot" refusal. Only recognised in languages where
    the reason says "bot" (English, German, ...); elsewhere the viewer just sees YouTube's reason."""
    return status.get('status') == 'LOGIN_REQUIRED' and 'bot' in (status.get('reason') or '').lower()


def _is_members_only(status):
    """A video for a channel's members ("Join this channel to get access to members-only content..."). Being a
    member doesn't help here: player requests go out signed out, and the clients that give playable streams refuse
    the TV sign-in (probed 2026-12-10, #1668). The TV player, which takes it, offers only SABR streams, played
    through inputstream.sabr when it solves their n (see router.Plugin._tv_fallback). Nothing but the reason
    marks it, so it's recognised by its word for members in the languages below; elsewhere the viewer sees
    YouTube's reason."""
    reason = (status.get('reason') or '').lower()
    return status.get('status') == 'UNPLAYABLE' and any(word in reason for word in MEMBER_WORDS)


def selected_channel_handle(resp):
    """The selected identity's channel handle in an account switcher answer (account/accounts_list), or None when
    it has no channel."""
    for node in walk_dicts(resp):
        item = node.get('accountItem') or node.get('accountItemRenderer')
        if isinstance(item, dict) and item.get('isSelected') and item.get('hasChannel', True):
            handle = text(item.get('channelHandle'))
            return handle if handle.startswith('@') else None
    return None


def clip_range(params):
    """(start, end) in seconds of a clip, from the params of the watch endpoint its address resolves to: field 50
    holds the clip, its fields 2 and 3 the start and end in milliseconds (then its id, title and description).
    None when they aren't there."""
    try:
        clip = next((value for number, value in protobuf_fields(_urlsafe_b64(params)) if number == 50), None)
        times = {number: value for number, value in protobuf_fields(clip or b'') if number in (2, 3)}
    except (ValueError, IndexError):
        return None
    if not isinstance(times.get(2), int) or not isinstance(times.get(3), int) or times[3] <= times[2]:
        return None
    return times[2] / 1000.0, times[3] / 1000.0


def _urlsafe_b64(value):
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def protobuf_fields(data):
    """(field number, value) of a protobuf message's varint and length-delimited fields, in order: an int for a
    varint, bytes otherwise. Raises ValueError on any other wire type."""
    at = 0
    while at < len(data):
        key, at = _varint(data, at)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, at = _varint(data, at)
        elif wire == 2:
            length, at = _varint(data, at)
            value, at = data[at:at + length], at + length
        else:
            raise ValueError('protobuf wire type %d' % wire)
        yield number, value


def _varint(data, at):
    """(value, position after it) of the varint at `at`."""
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7f) << shift
        shift += 7
        if byte < 0x80:
            return value, at


def new_cpn():
    """A client playback nonce: the random id a player request and its stats reports share."""
    return ''.join(random.choice(CPN_CHARS) for _ in range(16))


def tv_player_body(video_id, timestamp=None):
    """The TV player request's body for playing: with the TV player's signatureTimestamp when it's known (see
    sts), without which YouTube's stream addresses are refused whatever their n becomes."""
    body = _player_body(video_id, new_cpn(), TV)
    if timestamp:
        body['playbackContext']['contentPlaybackContext']['signatureTimestamp'] = timestamp
    return body


def _with_reload_token(body, token):
    """A player request's body with the SABR server's reload token, when it sent one."""
    if token:
        body['playbackContext']['reloadPlaybackContext'] = {'reloadPlaybackParams': {'token': token}}
    return body


def tracking_body(video_id, timestamp=None):
    """The history player request's body: with the TV player's signatureTimestamp when it's known (see sts)."""
    body = {'videoId': video_id, 'contentCheckOk': True, 'racyCheckOk': True}
    if timestamp:
        body['playbackContext'] = {'contentPlaybackContext': {'signatureTimestamp': timestamp}}
    return body


def _thumb(endpoint):
    thumbs = endpoint.get('thumbnail', {}).get('thumbnails', [])
    if thumbs:
        return thumbs[-1].get('url', '')
    return 'https://i.ytimg.com/vi/%s/oar2.jpg' % endpoint.get('videoId')

