# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Plugin entry: routes, directory listings, playback and the account/menu dialogs."""
import datetime
import json
import random
import sqlite3
import threading
import time
import urllib.parse

import xbmc
import xbmcgui
import xbmcplugin

from . import (
    allsubs,
    art,
    auth,
    clips,
    comments,
    compat,
    describe,
    descriptions,
    external,
    favourites,
    history,
    hls,
    http,
    icons,
    kodi,
    livechat,
    livedash,
    localfeed,
    localfeeds,
    localsubs,
    maintenance,
    mpd,
    overlay,
    pages,
    parser,
    playback,
    qr,
    rating,
    relay,
    sabr,
    seekpreview,
    sponsorblock,
    v7bookmarks,
    watchlater,
)
from .innertube import TV, WATCH_LATER, InnerTube, InnerTubeError

BASE_URL = 'plugin://%s/' % kodi.ADDON_ID
ROW_PAGES = 3  # pages of rows per listing at least: one page holds only three or four rows
RELATED_PAGES = 5  # pages of related videos per listing at least: YouTube offers a few pages of 30
# The channel_rows setting: a channel's other rows (Shorts, Live, Playlists) above its uploads, grouped, or hidden.
CHANNEL_ROWS_SHOW, CHANNEL_ROWS_GROUP, CHANNEL_ROWS_HIDE = 0, 1, 2
# The playlists_page setting: the account's Playlists page as one list, with Owned and Saved folders above it, or
# only those folders.
PLAYLISTS_ALL, PLAYLISTS_FOLDERS_ABOVE, PLAYLISTS_FOLDERS_ONLY = 0, 1, 2
PLAYLISTS_PAGE = 'FEplaylist_aggregation'
LOCAL_FEED_PAGE = 50  # videos on a page of the local subscriptions' feed
NO_WATCHED_STATE = -2  # a play count neither watched nor unwatched (see _give_overlay): Kodi reads -1, not set, as 0
# Search this channel leaves a channel's page for its videos' menus.
HIDE_CHANNEL_SEARCH = 'hide_channel_search'
# The menu_hidden setting: the add-on's video menu entries a viewer can leave out, in settings order. Kodi's own
# entries (Queue item, Play next, Information, Mark as watched) aren't the add-on's to leave out.
MENU_SETTING = 'menu_hidden'
# Whether the TV interface's video menus leave out what menu_hidden names too.
MENU_HIDDEN_TV = 'menu_hidden_tv'
# The channel_menu_hidden setting: the add-on's channel menu entries a viewer can leave out, in settings order.
CHANNEL_MENU_SETTING = 'channel_menu_hidden'
CHANNEL_MENU_ENTRIES = ('pin', 'subscribe', 'local_subscription', 'local_feeds', 'favourite')
# Settings that put Shuffle and Play random in playlists' menus, beside Play all (see playlist_play_entries).
MENU_SHUFFLE = 'menu_shuffle'
MENU_PLAY_RANDOM = 'menu_play_random'
MENU_ENTRIES = ('quality', 'play_mode', 'from_start', 'channel', 'related', 'comments', 'chapters', 'rate',
                'watch_later', 'save_to_playlist', 'subscribe', 'local_subscription', 'local_feeds', 'favourite')
# External players' settings: offer one video stream, audio stream or caption track, as players that read every
# stream offered before they start (MPV) take 15-40 seconds over a whole manifest.
SINGLE_VIDEO, SINGLE_AUDIO, SINGLE_SUBTITLE = 'single_video', 'single_audio', 'single_subtitle'
ISA = 'inputstream.adaptive'
RATE_TIMEOUT = 2  # seconds for the read of a format's index: playback waits on it
DASH_MIME = 'application/dash+xml'
HLS_MIME = 'application/vnd.apple.mpegurl'


def error_message(exc):
    """A short, TV-friendly message for a failed request; the raw error goes to the log."""
    status = getattr(exc, 'status', None)
    if status == 0:
        string_id = 30138
    elif status in (403, 429):
        string_id = 30135
    elif status in (400, 404):
        string_id = 30136
    elif status and status >= 500:
        string_id = 30137
    else:
        return kodi.formatted(30129, exc)
    return kodi.string(string_id)


def format_count(value):
    """'456789' -> '456,789'; text YouTube already formatted ('456K') is kept."""
    value = str(value)
    return f'{int(value):,}' if value.isdigit() else value


C_INT_MAX = 2 ** 31 - 1


def c_int(value):
    """Clamp for InfoTag setters that take a C int: 32-bit Kodi builds (the Vero) overflow on
    view counts above about 2.1 billion."""
    return min(int(value), C_INT_MAX)


def header_playlist(browse_id):
    """The playlist a page's header can play: the playlist itself, or a channel's uploads."""
    browse_id = browse_id or ''
    if browse_id.startswith('VL'):
        return browse_id[2:]
    if browse_id.startswith('UC'):
        return 'UU' + browse_id[2:]
    return None


def format_time(seconds):
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return '%d:%02d:%02d' % (hours, rest // 60, rest % 60) if hours else '%d:%02d' % (rest // 60, rest % 60)


def is_mix(playlist_id):
    """YouTube Mixes (RD...) are generated on the fly and can't be browsed as a playlist page."""
    return (playlist_id or '').startswith('RD')


def video_id_of(item):
    return item['target'].get('video_id') or item.get('id')


def channel_of(item):
    """The channel an item is, or belongs to."""
    browse_id = item['target'].get('browse_id') or ''
    return browse_id if browse_id.startswith('UC') else item.get('channel_id')


def video_plot(item, known, threshold):
    """The info panel's text: channel, subscribers, age, views and likes, then status, then the
    description."""
    known = known or {}
    lines = [' • '.join(x for x in _plot_facts(item, known) if x), ' • '.join(_plot_status(item, threshold))]
    if known.get('d'):
        lines.append('\n' + known['d'])
    else:
        lines.extend(_tile_extras(item, ' '.join(lines)))
    return '\n'.join(line for line in lines if line)


def _plot_facts(item, known):
    """Channel, subscribers, age, views and likes. `known` is what the watch page said, keyed by one
    letter to keep the descriptions store small (s subscribers, t/p age, l likes); it fills what the
    tile lacks."""
    facts = [item['channel'], item.get('subscribers') or known.get('s'),
             item['published'] or known.get('t') or known.get('p')]
    if item['views']:
        facts.append(kodi.formatted(30304 if item['live'] else 30303, '{:,}'.format(item['views'])))
    if known.get('l'):
        facts.append(kodi.formatted(30305, format_count(known['l'])))
    return facts


def fact_properties(item, known):
    """A listed video's facts as ListItem properties for skins (#1744, overlay.FACTS): its channel's subscribers,
    its views and likes and when it was published, as its plot shows them, and its upload_date (in the short date
    format of Kodi's regional settings, see localized_date) once its watch page has given it. `known` is what the
    watch page said (see _plot_facts). Those not known are left out."""
    return dict(watch_page_facts(known), **_known_facts({
        'subscribers': item.get('subscribers'), 'views': format_count(item['views']) if item['views'] else '',
        'published': item['published']}))


def playing_fact_properties(info, known):
    """fact_properties for the video about to play: from its player response's details (parser.video_details),
    and what its watch page said, if it was read (`known`), for what those lack."""
    return dict(watch_page_facts(known), **_known_facts({
        'subscribers': info.get('subscribers'), 'views': format_count(info['views']) if info['views'] else '',
        'likes': format_count(info['likes']) if info.get('likes') else '',
        'published': info.get('published') or info.get('date'),
        'upload_date': localized_date(info.get('date'))}))


def localized_date(iso_date):
    """'2026-12-20' in the short date format of Kodi's regional settings ('20.12.2026', '12/20/2026', ...);
    text that isn't an ISO date is returned as it is."""
    try:
        return datetime.date.fromisoformat(iso_date).strftime(xbmc.getRegion('dateshort'))
    except (TypeError, ValueError):
        return iso_date


def watch_page_facts(known):
    """The facts a video's watch page gave (the descriptions store's entry for it, see _plot_facts)."""
    known = known or {}
    return _known_facts({'subscribers': known.get('s'), 'likes': format_count(known['l']) if known.get('l') else '',
                         'published': known.get('t') or known.get('p'),
                         'upload_date': localized_date(known.get('p'))})


def _known_facts(facts):
    return {name: value for name, value in facts.items() if value}


def set_properties(li, properties):
    for name, value in properties.items():
        li.setProperty(name, value)


def _plot_status(item, threshold):
    """Live or upcoming, the tile's badges, and how much of it has been watched."""
    status = []
    if item['live']:
        status.append(kodi.string(30127))
    elif item.get('upcoming'):
        status.append(item['upcoming'])
    status.extend(item['badges'])
    if item['watched_pct'] >= threshold:
        status.append(kodi.string(30142))
    elif item['watched_pct'] > 0:
        status.append(kodi.formatted(30141, item['watched_pct']))
    return status


def _tile_extras(item, said):
    """Lines from the tile that say more than `said` already does (e.g. "Scheduled for ..."), for when
    there's no description to show instead. Counts are dropped: the facts line has them."""
    extras = []
    for line in item['plot_lines']:
        parts = [p for p in line.split(' • ') if p and p not in said and not parser.is_count(p)]
        if parts:
            extras.append(' • '.join(parts))
    return extras


def _order_videos(videos, order, start):
    """Put a playlist's videos in place in the order asked for: 'reverse', 'shuffle', or 'random' (one of them,
    picked at random, alone). A chosen first video keeps the playlist's order, so shuffle and random are ignored
    then."""
    if order == 'reverse':
        videos.reverse()
    elif order == 'shuffle' and not start:
        random.shuffle(videos)
    elif order == 'random' and not start and videos:
        videos[:] = [random.choice(videos)]


def playlist_play_entries(playlist_id):
    """A playlist's menu entries that play it: Play all, then Shuffle and Play random (one of its videos, picked
    at random) unless their settings leave them out."""
    entries = [(kodi.string(30126), 'RunPlugin(%s)' % url_for('play_playlist', list=playlist_id))]
    for setting, label, order in ((MENU_SHUFFLE, 30414, 'shuffle'), (MENU_PLAY_RANDOM, 30415, 'random')):
        if kodi.setting_bool(setting):
            entries.append((kodi.string(label), 'RunPlugin(%s)' % url_for('play_playlist', list=playlist_id,
                                                                          order=order)))
    return entries


def _details_plot(info):
    """The Info dialog's plot: a facts line (channel, subscribers, date, views, likes), then the
    description."""
    facts = [x for x in (info['channel'], info.get('subscribers'), info.get('published') or info.get('date'),
                         kodi.formatted(30303, '{:,}'.format(info['views'])) if info['views'] else '',
                         kodi.formatted(30305, format_count(info['likes'])) if info.get('likes') else '') if x]
    plot = info['plot']
    if facts:
        plot = ' • '.join(facts) + ('\n\n' + plot if plot else '')
    return plot


def _set_details_tag(tag, info):
    """Fill a video's info tag from its watch page details. The channel stands in as both studio and
    director, which is where skins show who made a video."""
    tag.setMediaType('video')
    tag.setTitle(info['title'])
    tag.setPlot(_details_plot(info))
    if info['channel']:
        tag.setStudios([info['channel']])
        tag.setDirectors([info['channel']])
    if info['duration']:
        tag.setDuration(info['duration'])
    if info['tags']:
        tag.setTags(info['tags'][:20])
    if info['views']:
        tag.setVotes(c_int(info['views']))
    if info.get('date'):
        tag.setPremiered(info['date'])
    if info.get('genre'):
        tag.setGenres([info['genre']])


def _upload_stamp(known):
    """A video's upload time for Kodi's setDateTime: the exact time when the upload time was read, which also
    orders a day's uploads, else noon UTC of the upload date, which shows as that day in every timezone
    within 12 hours of UTC (midnight showed as the day before west of it)."""
    known = known or {}
    if known.get('u'):
        return known['u']
    return known['p'] + 'T12:00:00Z' if known.get('p') else ''


def _folder_url(item):
    """Where a channel, playlist or other folder tile leads, or None for tiles that lead nowhere here.
    A playlist's page is VL<playlist id>; it opens that page whether the tile points at the page or at
    the playlist's first video (a "play all" tile)."""
    target = item['target'] or {}
    kind = item['kind']
    if kind == 'playlist' or (target.get('type') == 'video' and target.get('playlist_id') and kind != 'video'):
        playlist_id = target.get('playlist_id') or (target.get('browse_id') or '')[2:] or item.get('id')
        browse_id = target.get('browse_id') if target.get('type') == 'browse' else 'VL' + playlist_id
        return url_for('browse', id=browse_id, title=item['title'])
    if target.get('type') == 'browse':
        return url_for('browse', id=target['browse_id'], params=target.get('params'), title=item['title'])
    if target.get('type') == 'search':
        return url_for('search', q=target['query'], params=target.get('params'))
    if target.get('type') == 'play_playlist':
        return url_for('browse', id='VL' + target['playlist_id'], title=item['title'])
    return None


def channel_page_tab(tab):
    """A subscribed channel's tab, leading to the channel's own page (as Go to channel does) rather than to the
    Subscriptions feed narrowed to that channel, which has its uploads only and none of its other rows."""
    channel_id = tab.get('channel_id') or ''
    if not channel_id.startswith('UC'):
        return tab
    return dict(tab, target={'type': 'browse', 'browse_id': channel_id})


def _folder_plot(item):
    lines = list(item['plot_lines'])
    if item['badges']:
        lines.append(' • '.join(item['badges']))
    return '\n'.join(lines)


def _shelf_page(desc, shelf):
    """(browse id, params) of the page a row opens, or None when the row only lists its own items.

    Prefer the row's own full page (Library: History -> FEhistory, Liked videos -> VLLL), or the playlist
    every item belongs to (Watch later -> VLWL)."""
    endpoint = shelf.get('endpoint') or {}
    # A channel's Videos / Popular videos / Playlists rows point back at the channel with a web tab's
    # params, which the TV client ignores: it returns the channel page again. The row pages by itself.
    same_page = endpoint.get('browse_id') == desc.get('id') and not desc.get('ctoken')
    if endpoint.get('type') == 'browse' and endpoint.get('browse_id') and not same_page:
        return endpoint['browse_id'], endpoint.get('params')
    if endpoint.get('type') == 'search' and endpoint.get('query'):
        return None  # opens its search results instead
    if is_library_playlists_row(desc, shelf):
        return PLAYLISTS_PAGE, None
    playlists = {i['target'].get('playlist_id') for i in shelf['items'] if i['kind'] == 'video'}
    if len(playlists) == 1 and None not in playlists and not is_mix(next(iter(playlists))):
        return 'VL' + next(iter(playlists)), None
    return None


def is_library_playlists_row(desc, shelf):
    """Whether a row is Library's Playlists: a row of the Library page of nothing but playlists. YouTube gives it no
    page of its own, so it lists only the few playlists it shows (#1735); the account's Playlists page has them all."""
    return (desc.get('id') == 'FElibrary' and not desc.get('ctoken') and bool(shelf['items'])
            and all(item['kind'] == 'playlist' for item in shelf['items']))


def _related_batch(page):
    """A watch page's related videos (every row of them) and the token for the next page of them."""
    return [i for s in page['shelves'] for i in s['items']], page['continuation']


def _folder_menu(item, subscribed=None, local=None, own_channel=None, favourite_keys=None, hidden=frozenset()):
    """Pin (and Subscribe or Unsubscribe when signed in, with `subscribed` the account's channel ids, and
    adding to or removing from the local subscriptions, with `local` their ids) for channels, Play all (and
    Shuffle and Play random, see playlist_play_entries) for playlists, and Remove from library for a playlist
    saved from another channel than `own_channel`, the account's (see own_channel); then, with `favourite_keys`
    (favourites.kept_keys()), adding a channel or playlist to the favourites or removing it. A channel's menu goes
    without the entries `hidden` names (CHANNEL_MENU_ENTRIES keys, see hidden_channel_menu_entries)."""
    menu = _folder_menu_entries(item, subscribed, local, own_channel)
    entry = favourite_of(item) if favourite_keys is not None else None
    if entry:
        menu.append(('favourite', favourite_entry(entry, (entry['kind'], entry['id']) in favourite_keys)))
    if not is_channel_item(item):
        hidden = frozenset()
    return [entry for key, entry in menu if key not in hidden]


def is_channel_item(item):
    return item['kind'] == 'channel' or ((item['target'] or {}).get('browse_id') or '').startswith('UC')


def hidden_channel_menu_entries():
    """The channel menu entries the channel_menu_hidden setting leaves out: CHANNEL_MENU_ENTRIES keys."""
    return frozenset(key for key in kodi.setting(CHANNEL_MENU_SETTING).split('|') if key in CHANNEL_MENU_ENTRIES)


def _folder_menu_entries(item, subscribed=None, local=None, own_channel=None):
    """_folder_menu's entries but the favourites one, each with its CHANNEL_MENU_ENTRIES key (None for a
    playlist's)."""
    target = item['target'] or {}
    browse_id = target.get('browse_id') or ''
    menu = []
    if is_channel_item(item):
        menu.append(('pin', (kodi.string(30106), 'RunPlugin(%s)' % url_for(
            'pin', id=browse_id or item.get('id'), params=target.get('params'), title=item['title'],
            thumb=item.get('thumb')))))
        if subscribed is not None and browse_id.startswith('UC'):
            menu.append(('subscribe', subscription_entry(browse_id, item['title'], browse_id in subscribed)))
        if local is not None and browse_id.startswith('UC'):
            menu.append(('local_subscription', local_subscription_entry(browse_id, item['title'], browse_id in local)))
            menu.append(('local_feeds', local_feeds_entry(browse_id, item['title'])))
    if item['kind'] == 'playlist':
        playlist_id = playlist_id_of(item)
        menu.extend((None, entry) for entry in playlist_play_entries(playlist_id))
        if is_saved_playlist(item, own_channel):
            menu.append((None, (kodi.string(30334), 'RunPlugin(%s)' % url_for('playlist/unsave', list=playlist_id))))
    return menu


def own_channel(items):
    """The signed-in account's channel, as a listing of the account's playlists gives it: Watch later and Liked
    videos belong to it. None when the listing has neither (it isn't the account's playlists)."""
    return next((channel_of(item) for item in items if item['kind'] == 'playlist'
                 and playlist_id_of(item) in ('WL', 'LL')), None)


def uploads_playlist(channel_id):
    """The browse id of a channel's Uploads playlist: UU and the channel id after its UC."""
    return 'VLUU' + channel_id[2:]


def is_saved_playlist(item, own):
    """Whether a listed playlist was saved from another channel, rather than made by the account: its channel
    isn't the account's. YouTube lets the TV sign-in take those out of the library, but not delete its own."""
    channel = channel_of(item)
    return bool(own and channel and channel != own)


def split_own_playlists(items, own):
    """(owned, saved) playlists of the account's Playlists page: those of its channel, Watch later and Liked videos
    among them, and the rest, saved from other channels or a Mix (which has no channel)."""
    playlists = [item for item in items if item['kind'] == 'playlist']
    if not own:
        return playlists, []
    owned = [item for item in playlists if channel_of(item) == own]
    return owned, [item for item in playlists if item not in owned]


def playlist_id_of(item):
    target = item['target'] or {}
    browse_id = target.get('browse_id') or ''
    return browse_id[2:] if browse_id.startswith('VL') else (target.get('playlist_id') or item.get('id'))


def _player_error_message(exc):
    """What to tell the viewer when YouTube offers no streams."""
    # YouTube's own playability reasons ("Video unavailable") read fine; HTTP failures don't.
    # An upcoming stream's reason already says it all ("This live event will begin in 61 minutes.").
    if exc.status is not None:
        return error_message(exc)
    if getattr(exc, 'bot_check', False):
        # YouTube's own wording ("Sign in to confirm...") reads as if signing in to the add-on would
        # help, but it judges the connection: see InnerTube.player.
        return kodi.string(30183)
    if getattr(exc, 'members_only', False):
        # YouTube's "Join this channel..." reads as if joining would help, members included: see
        # innertube._is_members_only.
        return kodi.string(30393)
    if str(exc) in ('', 'unplayable'):
        return kodi.string(30120)
    return str(exc)


def _is_live(resp):
    """A live stream (or one only offered as HLS, which a DASH manifest can't address)."""
    data = resp.get('streamingData', {})
    return bool(resp.get('videoDetails', {}).get('isLive')) or bool(
        data.get('hlsManifestUrl') and not any(f.get('initRange') for f in data.get('adaptiveFormats', [])))


# The player client whose live HLS carries the sound in each variant's own segments.
MUXED_LIVE_CLIENT = 'android'
# The player client inputstream.sabr plays the app clients' streams from, videos and live streams alike. YouTube
# serves its SABR without attestation (stream protection status 1), where the visionOS client's turns to
# "attestation required" (a PO token, which the add-on can't make) 30 to 45 seconds in, and playback ends (seen
# 2026-12-20). Its live formats also include VP9 (1440p and up where the stream has them), where the Apple
# clients' live formats are H.264 only, up to 1080p.
SABR_CLIENT = 'android'
# The player client asked for a video's HLS, when no DASH manifest can be served for it (see _hls_item): the Android
# client gives HLS for live streams only, and the visionOS client has no videos made for kids.
HLS_CLIENT = 'ios'


def _demuxed_hls(resp):
    """Whether a live stream's HLS keeps its sound apart: video-only variants, the sound as separate renditions
    of packed audio (AAC with an ID3 timestamp, segment by segment). The Apple clients get it that way."""
    return '/demuxed/1/' in (resp.get('streamingData', {}).get('hlsManifestUrl') or '')


def _subtitle_languages(hl):
    """Languages to offer machine-translated captions in: the setting (or Kodi's language) plus extras."""
    languages = [x.strip() for x in (kodi.setting('subs_translate').strip() or hl).split(',')]
    return languages + [x.strip() for x in kodi.setting('subs_more').split(',') if x.strip()]


def _rate_kind(resp, ua):
    """mpd.rate_kind() for the video, from one small read of the start of the smallest MP4 format's
    index. None, so the manifest keeps YouTube's whole frame rates, when it doesn't answer."""
    candidates = mpd.index_candidates(resp.get('streamingData', {}).get('adaptiveFormats', []))
    if not candidates:
        kodi.log('frame rate: no MP4 video index, using whole rates')
        return None
    fmt, byte_range = candidates[0]
    try:
        # background: it is optional, so it is refused rather than queued while the host holds requests
        _, index = http.request(fmt['url'], headers={'User-Agent': ua, 'Range': 'bytes=' + byte_range},
                                timeout=RATE_TIMEOUT, priority=http.BACKGROUND)
    except http.HTTPError as exc:
        kodi.log('frame rate: unknown, using whole rates: index of %s not read (%s)' % (fmt['itag'], exc))
        return None
    kind, reason = mpd.rate_kind(index, fmt['fps'])
    if kind:
        kodi.log('frame rate: %s, from the index of %s' % (kind, fmt['itag']))
    else:
        kodi.log('frame rate: unknown, using whole rates: index of %s: %s' % (fmt['itag'], reason))
    return kind


def _proxy_subtitles(video_id, subs, ua, port):
    """Point subtitles at the local server, which retries YouTube's rate limits (429 on translated
    tracks) and returns an empty track instead of an error."""
    with open(kodi.temp_file('%s.subs.json' % video_id), 'w', encoding='utf-8') as handle:
        json.dump({'ua': ua, 'urls': [s['url'] for s in subs]}, handle)
    for index, sub in enumerate(subs):
        extension = mpd.SUBTITLE_FORMATS[sub.get('format', 'vtt')][1]
        sub['url'] = 'http://127.0.0.1:%s/sub/%s/%d.%s' % (port, video_id, index, extension)


def _blank_subtitles(video_id, ua, port):
    """One subtitle track with no text, which the local server answers without asking YouTube. Kodi keeps the
    number of the subtitle track when a video replaces the one playing: if the new one has no subtitles to take
    its place, Kodi turns off the stream with that number in the new video, which can be its audio."""
    _proxy_subtitles(video_id, [], ua, port)  # no addresses, so every track asked for is empty
    return [{'url': 'http://127.0.0.1:%s/sub/%s/0.vtt' % (port, video_id), 'lang': 'und',
             'label': xbmc.getLocalizedString(231)}]  # Kodi's "None"


def _video_codecs():
    """The Video formats setting, as codec families."""
    return [c for c in kodi.setting('video_codecs').split(',') if c in mpd.SUPPORTED_VIDEO] or list(mpd.SUPPORTED_VIDEO)


def _audio_codecs():
    """The Audio formats setting, as codec families."""
    return [c for c in kodi.setting('audio_codecs').split(',') if c in mpd.SUPPORTED_AUDIO]


def _subtitles(resp, hl, fmt=None):
    """The caption tracks the Subtitles settings ask for, in their format unless `fmt` names one; only one with
    the single_subtitle setting."""
    subs = mpd.subtitle_tracks(resp, kodi.setting_bool('subs_asr'), _subtitle_languages(hl),
                               mode=kodi.setting('subs_mode') or 'all',
                               fmt=fmt or kodi.setting('subs_format') or 'vtt')
    return one_subtitle(subs, hl) if kodi.setting_bool(SINGLE_SUBTITLE) else subs


def one_subtitle(subs, hl):
    """The one caption track to offer: the first in Kodi's language `hl` (uploaded tracks come first), else the
    first. For players that read every track offered before they start (MPV)."""
    wanted = [sub for sub in subs if sub['lang'].split('-')[0] == hl.split('-')[0]]
    return (wanted or subs)[:1]


def manifest_height(max_quality, single_video):
    """The height to cut the manifest down to. With one video stream (single_video) that's the Maximum quality
    setting, as ISA has no other streams to keep within it; otherwise only where ISA can't cap it."""
    return max_quality if single_video else manifest_height_cap(max_quality)


# ISA's resolution caps (inputstream.adaptive.chooser_resolution_max), tallest first.
ISA_RESOLUTIONS = ((2160, '4K'), (1440, '1440p'), (1080, '1080p'), (720, '720p'), (480, '480p'))


def isa_resolution_cap(max_quality):
    """The Maximum quality setting as ISA's resolution cap, '' for none. ISA applies it in its Adaptive and
    Fixed resolution modes only, so in Manual OSD and Ask quality every resolution stays on offer."""
    if not max_quality or max_quality > ISA_RESOLUTIONS[0][0]:
        return ''
    return next((name for height, name in ISA_RESOLUTIONS if height <= max_quality), '')


def manifest_height_cap(max_quality):
    """The Maximum quality setting where ISA can't cap it (below its lowest cap, 480p): the manifest is
    cut down to it instead. 0 otherwise."""
    return max_quality if 0 < max_quality < ISA_RESOLUTIONS[-1][0] else 0


def _stream_item(path, mime, ua, from_start=False):
    """The ListItem inputstream.adaptive plays, with YouTube's user agent on every request. A live stream starts at
    the live edge, or with `from_start` at the start of what YouTube keeps of it (about the last hour)."""
    headers = 'User-Agent=%s' % urllib.parse.quote(ua)
    li = xbmcgui.ListItem(path=path, offscreen=True)
    li.setMimeType(mime)
    li.setContentLookup(False)
    li.setProperty('inputstream', ISA)
    li.setProperty(ISA + '.manifest_headers', headers)
    li.setProperty(ISA + '.stream_headers', headers)
    if from_start:
        li.setProperty(ISA + '.play_timeshift_buffer', 'true')
    return li


def from_start_entry(video_id):
    """Play from the start, for a live stream: from the start of what YouTube keeps of it, not the live edge."""
    return kodi.string(30344), 'PlayMedia(%s)' % url_for('play', v=video_id, from_start=1)


def _relayed(address, video_id):
    """YouTube's HLS address, or the service's relay address for it when video goes through the proxy."""
    port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
    if port and relay.enabled():
        return relay.url(address, port, video_id)
    return address


# The stream_selection setting: ISA's own Stream selection setting (0), or one of its modes for the add-on's videos.
STREAM_SELECTION = 'stream_selection'
STREAM_SELECTION_TYPES = {1: 'adaptive', 2: 'manual-osd', 3: 'fixed-res', 4: 'ask-quality'}


def stream_selection_type(setting):
    """ISA's stream selection type for a video as the stream_selection setting says; None leaves it to ISA's own
    setting. Manual OSD lists each of a codec's resolutions in the player's video settings, where Adaptive lists
    only its best."""
    return STREAM_SELECTION_TYPES.get(setting)


def _cap_resolution(li):
    """Hand the Maximum quality setting to ISA, which keeps the manifest whole for its other modes."""
    cap = isa_resolution_cap(kodi.setting_int('max_quality'))
    if cap:
        li.setProperty(ISA + '.chooser_resolution_max', cap)


def video_label(item):
    """A video's listing label, flagged when it is live or upcoming."""
    if item['live']:
        return '[COLOR red]%s[/COLOR] %s' % (kodi.string(30127), item['title'])
    if item.get('upcoming'):
        return '[COLOR yellow]%s[/COLOR] %s' % (item['upcoming'], item['title'])
    return item['title']


def _set_video_tag(tag, item, known, threshold):
    """Fill a video's info tag: plot, channel, duration, watch progress, badges and views."""
    tag.setMediaType('video')
    tag.setTitle(item['title'])
    plot = video_plot(item, known, threshold)
    tag.setPlot(plot)
    # Some views (Estuary's Poster, Shift, Fanart) show the outline instead of the plot when it is set.
    tag.setPlotOutline(plot)
    if known and known.get('p'):
        tag.setPremiered(known['p'])
    if item['channel']:
        tag.setStudios([item['channel']])
        tag.setDirectors([item['channel']])
    if item['duration']:
        tag.setDuration(item['duration'])
        if 0 < item['watched_pct'] < threshold:
            tag.setResumePoint(item['duration'] * item['watched_pct'] / 100.0, item['duration'])
    if item['watched_pct'] >= threshold:
        tag.setPlaycount(1)
    if item['badges']:
        tag.setTags(item['badges'])
    if item['views']:
        tag.setVotes(c_int(item['views']))


# Codec families -> their names in the Preferred video codec setting.
CODEC_NAMES = {'avc1': 30060, 'vp9': 30058, 'av01': 30059}


def format_bitrate(bits_per_second):
    """'2.1 Mbps', '850 kbps'."""
    if bits_per_second >= 1000000:
        return '%.1f Mbps' % (bits_per_second / 1000000.0)
    return '%d kbps' % round(bits_per_second / 1000.0)


def quality_label(height, fps, hdr=False, codec=None, bitrate=0):
    """'1080p60 HDR', '720p' as YouTube names a quality, then the codec and bitrate when known:
    '1080p • VP9 • 2.1 Mbps'."""
    parts = ['%dp%s%s' % (height, fps if fps > 30 else '', ' HDR' if hdr else '')]
    if codec:
        parts.append(kodi.string(CODEC_NAMES[codec]) if codec in CODEC_NAMES else codec)
    if bitrate:
        parts.append(format_bitrate(bitrate))
    return ' • '.join(parts)


def _select_quality(labels):
    """The index of the quality the viewer picks, -1 when they cancel."""
    return xbmcgui.Dialog().select(kodi.string(30185), labels)


def _sort_methods(items, dated):
    """Kodi's sort options for a listing: YouTube's order and the title always; with videos listed, also
    the upload date (when any listed video's is known), duration, channel and whether it was watched."""
    methods = [xbmcplugin.SORT_METHOD_UNSORTED, xbmcplugin.SORT_METHOD_LABEL]
    if any(i.get('kind') == 'video' for i in items):
        if dated:
            methods.append(xbmcplugin.SORT_METHOD_DATE)
        methods.extend((xbmcplugin.SORT_METHOD_DURATION, xbmcplugin.SORT_METHOD_STUDIO,
                        xbmcplugin.SORT_METHOD_PLAYCOUNT))
    return methods


def audio_only():
    """Whether the Audio only setting is on."""
    return kodi.setting_bool('audio_only')


def other_mode_label():
    """The menu label for playing the other way round from the Audio only setting."""
    return kodi.string(30258) if audio_only() else kodi.string(30240)


def other_mode():
    """The way to play the other way round from the Audio only setting: 'video' or 'audio'."""
    return 'video' if audio_only() else 'audio'


def _other_mode_entry(video_id):
    """'Play (audio only)', or 'Play (with video)' when the Audio only setting is on."""
    return other_mode_label(), 'RunPlugin(%s)' % url_for('play_as', v=video_id, mode=other_mode())


def _video_menu(item, video_id, channel_id, signed_in=False, in_watch_later=False, subscribed=None,
                local=None, external_player=False, kodi_player=False, hidden=frozenset(), favourite_keys=None):
    """A video's context menu (see _video_menu_entries) and, with `favourite_keys` (favourites.kept_keys()), adding it
    to the favourites or removing it, without the entries `hidden` names (MENU_ENTRIES keys, as
    hidden_menu_entries reads them from the menu_hidden setting)."""
    entries = _video_menu_entries(item, video_id, channel_id, signed_in, in_watch_later, subscribed, local,
                                  external_player, kodi_player)
    if favourite_keys is not None:
        entries.append(('favourite', favourite_entry(favourite_of(item, channel_id),
                                                     ('video', video_id) in favourite_keys)))
    return [entry for key, entry in entries if key not in hidden]


def _video_menu_entries(item, video_id, channel_id, signed_in=False, in_watch_later=False, subscribed=None,
                        local=None, external_player=False, kodi_player=False):
    """A video's context menu entries, each with its MENU_ENTRIES key (None for those always shown): play at a
    chosen quality, audio only (or with video when audio only is the setting) or a live stream from the start,
    with an external player (when Kodi has one), with Kodi's own player (when the default player is external), its
    channel, related videos, comments, chapters, and when signed in: rating it, saving it to (or, listed there,
    removing it from) Watch later, saving it to the account's playlists, removing it from the account's own
    playlist it's listed in, and subscribing to its channel or unsubscribing (`subscribed` is the account's
    channel ids); then adding its channel to the local subscriptions or removing it (`local` is their ids)."""
    menu = []
    if not item.get('upcoming'):
        menu.append(('quality', (kodi.string(30184), 'PlayMedia(%s)' % url_for('play', v=video_id, choose=1))))
    if not item.get('upcoming') and not item['live']:
        menu.append(('play_mode', _other_mode_entry(video_id)))
    if item['live']:
        menu.append(('from_start', from_start_entry(video_id)))
    if external_player and not item.get('upcoming'):
        menu.append((None, external_player_entry(video_id)))
    if kodi_player and not item.get('upcoming'):
        menu.append((None, kodi_player_entry(video_id)))
    if channel_id:
        menu.append(('channel', (kodi.string(30103), 'Container.Update(%s)' % url_for(
            'browse', id=channel_id, title=item['channel']))))
    else:  # the tile names no channel id (Home's rows): looked up once chosen (see Plugin.go_to_channel)
        menu.append(('channel', (kodi.string(30103), 'RunPlugin(%s)' % url_for(
            'channel/of', v=video_id, title=item['channel'] or None))))
    menu.append(('related', (kodi.string(30104), 'Container.Update(%s)' % url_for('related', v=video_id))))
    if not item.get('upcoming'):
        menu.append(('comments', comments_entry(video_id)))
    if not item['live'] and not item['short']:
        menu.append(('chapters', (kodi.string(30139), 'RunPlugin(%s)' % url_for('chapters', v=video_id))))
    if signed_in and not item.get('upcoming'):
        menu.append(('rate', (kodi.string(30253), 'RunPlugin(%s)' % url_for('rate', v=video_id))))
    if signed_in:
        menu.append(('watch_later', watch_later_entry(video_id, in_watch_later)))
        menu.append(('save_to_playlist', save_to_playlist_entry(video_id)))
    entry = item.get('playlist_entry')
    if signed_in and entry and entry['playlist_id'] != WATCH_LATER:  # Watch later has its own entry
        menu.append((None, remove_from_playlist_entry(entry)))
    if signed_in and channel_id and subscribed is not None:
        menu.append(('subscribe', subscription_entry(channel_id, item['channel'], channel_id in subscribed)))
    if channel_id and local is not None:
        menu.append(('local_subscription', local_subscription_entry(channel_id, item['channel'],
                                                                     channel_id in local)))
        menu.append(('local_feeds', local_feeds_entry(channel_id, item['channel'])))
    return menu


def hidden_menu_entries():
    """The video menu entries the menu_hidden setting leaves out: MENU_ENTRIES keys, which Kodi keeps
    '|'-separated for a list setting."""
    return frozenset(key for key in kodi.setting(MENU_SETTING).split('|') if key in MENU_ENTRIES)


def comment_line(comment):
    """'@author • 149 likes • 3 days ago • 5 replies', leaving out what the comment hasn't got."""
    return ' • '.join([comment['author']] + comment_details(comment))


def comment_details(comment):
    """['149 likes', '3 days ago', '5 replies'], leaving out what the comment hasn't got."""
    parts = []
    if comment['likes']:
        parts.append(kodi.string(30317) % comment['likes'])
    if comment['published']:
        parts.append(comment['published'])
    if comment['replies']:
        parts.append(replies_label(comment['replies']))
    return parts


COMMENT_LABEL2 = '%P'  # Kodi's label mask for the production code, which holds a comment's details line


def _set_comment_info(li, comment):
    """What the skin's info panel shows for a comment: its author as the title, and comment_plot. YouTube gives
    a comment's age only as text ("2 days ago"), so it has no date of its own to set."""
    tag = li.getVideoInfoTag()
    tag.setTitle(comment['author'])
    tag.setPlot(comment_plot(comment))
    # With an info tag, Kodi writes Label2 from the sort method's mask instead of keeping the item's: the
    # listing's mask (COMMENT_LABEL2) reads the details line back from here.
    tag.setProductionCode(comment_line(comment))


def comment_plot(comment):
    """A comment's plot for the info panel: its author, then its likes, age and replies, then its full text."""
    lines = ['[B]%s[/B]' % comment['author']]
    details = ' • '.join(comment_details(comment))
    if details:
        lines.append(details)
    return '\n'.join(lines + ['', comment['text']])


def overlay_comment_item(comment, opens_replies=True):
    """A comment in the player overlay: its author, likes, age and replies, its author's picture and its text, with
    the token for its replies when it has some (and `opens_replies`: not for the comment heading its own replies)."""
    li = xbmcgui.ListItem(comment['author'], ' • '.join(comment_details(comment)), offscreen=True)
    _set_author_picture(li, comment.get('thumb'))
    li.setProperty('kind', 'comment')
    li.setProperty('author', comment['author'])
    li.setProperty('text', comment['text'])
    if opens_replies and comment.get('replies_token'):
        li.setProperty('replies_token', comment['replies_token'])
    return li


def remember_feed(store, videos):
    """Keep what the local feed says of each video (its description, upload time and channel) in `store`, as a watch
    page's would be, so listings show and sort by them; written once."""
    for index, video in enumerate(videos):
        store.remember(video['id'], video['description'], video['published'][:10],
                       {'c': video['channel_id'], 'u': describe.utc(video['published'])},
                       save=index == len(videos) - 1)


def feed_item(video):
    """A video of the local subscriptions' feed (see localfeed.parse) as the parser's item, to list as any other."""
    item = parser._item_base('video', video['title'], video['thumb'], {'type': 'video', 'video_id': video['id']})
    item.update(id=video['id'], channel=video['channel'], channel_id=video['channel_id'], views=video['views'],
                short=video['short'])
    return item


def overlay_video_item(item):
    """A related video in the player overlay: its title, channel and length, its thumbnail, and its id to play."""
    facts = [item['channel'], format_time(item['duration']) if item['duration'] else '']
    li = xbmcgui.ListItem(item['title'], ' • '.join(fact for fact in facts if fact), offscreen=True)
    relay.set_art(li, {'thumb': item['thumb']})
    li.setProperty('kind', 'video')
    li.setProperty('video_id', video_id_of(item))
    return li


def overlay_chat_item(message):
    """A live chat message in the player overlay: its author (and a Super Chat's amount), its author's picture and its
    text."""
    author = ' • '.join(part for part in (message['author'], message['amount']) if part)
    li = xbmcgui.ListItem(author, offscreen=True)
    _set_author_picture(li, message.get('thumb'))
    li.setProperty('kind', 'chat')
    li.setProperty('text', message['text'])
    return li


def _set_author_picture(li, thumb):
    """The author's picture of an overlay comment or chat message, for skins to draw (ListItem.Art(thumb)); Kodi's
    user icon when there's none."""
    relay.set_art(li, {'thumb': thumb or '', 'icon': thumb or 'DefaultUser.png'})


def overlay_notice_item(text):
    """A line of YouTube's own in the overlay's chat list, such as why a live stream has no chat."""
    li = xbmcgui.ListItem('', offscreen=True)
    li.setProperty('kind', 'notice')
    li.setProperty('text', text)
    return li


def replies_label(count):
    """'1 reply' or '5 replies'."""
    return kodi.string(30315) if count == 1 else kodi.string(30316) % count


def channel_search_in_menus():
    """Whether videos' menus offer Search this channel: when channel pages don't, because the hide_channel_search
    setting moves it, or channel_rows leaves out everything a channel lists above its videos."""
    return kodi.setting_bool(HIDE_CHANNEL_SEARCH) or kodi.setting_int('channel_rows') == CHANNEL_ROWS_HIDE


def channel_search_entry(channel_id, name):
    """'Search this channel', for a video's channel: in the video's menu when the channel's page doesn't show it."""
    return kodi.string(30343), 'RunPlugin(%s)' % url_for('channel/search/new', id=channel_id, title=name or None)


def comments_entry(video_id):
    """'Comments': lists the video's comments."""
    return kodi.string(30311), 'Container.Update(%s)' % url_for('comments', v=video_id)


def external_player_entry(video_id):
    """'Play with external player': hands the video to one of Kodi's external players (see external)."""
    return kodi.string(30299), 'RunPlugin(%s)' % url_for('play_external', v=video_id)


def offers_external_player():
    """Whether videos' menus offer an external player: the setting is on and Kodi has one."""
    return kodi.setting_bool('external_menu') and bool(external.players())


def kodi_player_entry(video_id):
    """'Play with Kodi's player': plays the add-on's own stream in Kodi's player, for when the external
    default player can't play the video."""
    return kodi.string(30307), 'RunPlugin(%s)' % url_for('play_kodi', v=video_id)


def offers_kodi_player():
    """Whether videos' menus offer Kodi's own player: Kodi's default player is an external one."""
    return kodi.setting_bool('external_default')


def subscription_entry(channel_id, name, subscribed):
    """'Subscribe', or 'Unsubscribe' for a channel the account already subscribes to."""
    if subscribed:
        return kodi.string(30267), 'RunPlugin(%s)' % url_for('subscribe', id=channel_id, name=name, remove=1)
    return kodi.string(30266), 'RunPlugin(%s)' % url_for('subscribe', id=channel_id, name=name)


def favourite_of(item, channel_id=None):
    """A listed channel, playlist or video as a favourite (see favourites), or None for anything else. A video's
    channel is `channel_id` when given (one its watch page named)."""
    target = item['target'] or {}
    browse_id = target.get('browse_id') or ''
    if item['kind'] == 'video':
        entry = {'kind': 'video', 'id': video_id_of(item), 'channel': item['channel'],
                 'channel_id': channel_id or item.get('channel_id')}
    elif item['kind'] == 'channel' or browse_id.startswith('UC'):
        entry = {'kind': 'channel', 'id': browse_id if browse_id.startswith('UC') else item.get('id')}
    elif item['kind'] == 'playlist':
        entry = {'kind': 'playlist', 'id': playlist_id_of(item), 'channel': item['channel'],
                 'channel_id': item.get('channel_id')}
    else:
        return None
    if not entry['id']:
        return None
    return dict(entry, title=item['title'], thumb=item.get('thumb') or '')


def favourite_entry(entry, listed):
    """'Add to favourites', or 'Remove from favourites' for one kept already."""
    if listed:
        return kodi.string(30377), 'RunPlugin(%s)' % url_for('favourites/remove', kind=entry['kind'], id=entry['id'])
    return kodi.string(30376), 'RunPlugin(%s)' % url_for(
        'favourites/add', kind=entry['kind'], id=entry['id'], title=entry['title'], thumb=entry['thumb'] or None,
        channel=entry.get('channel') or None, cid=entry.get('channel_id') or None)


def local_subscription_entry(channel_id, name, listed):
    """'Add to local subscriptions', or 'Remove from local subscriptions' for a channel already there."""
    if listed:
        return kodi.string(30291), 'RunPlugin(%s)' % url_for('local/remove', id=channel_id, name=name)
    return kodi.string(30290), 'RunPlugin(%s)' % url_for('local/add', id=channel_id, name=name)


def add_local_subscription(channel_id, name):
    """Add a channel to the local subscriptions and say so."""
    localsubs.add([{'id': channel_id, 'title': name or channel_id}])
    _notify(kodi.formatted(30292, name))


def remove_local_subscription(channel_id, name):
    """Take a channel off the local subscriptions after asking. Returns whether it was taken off."""
    if not xbmcgui.Dialog().yesno(kodi.ADDON.getAddonInfo('name'), kodi.formatted(30293, name)):
        return False
    localsubs.remove(channel_id)
    return True


def local_feeds_entry(channel_id, name):
    """'Local feeds...': which of the local feeds the channel is in (see choose_feeds)."""
    return kodi.string(30420), 'RunPlugin(%s)' % url_for('local/feeds/channel', id=channel_id, name=name)


def choose_feeds(channel_id, name):
    """Ask which local feeds a channel goes in, those it's in ticked, with New feed... last to make one for it.
    Returns whether anything changed."""
    kept = localfeeds.feeds()
    if not kept:
        feed_id = new_feed()
        if feed_id:
            localfeeds.set_membership(channel_id, name, {feed_id})
        return bool(feed_id)
    listed = localfeeds.containing(channel_id)
    labels = [feed['name'] for feed in kept] + [kodi.string(30421)]
    picked = xbmcgui.Dialog().multiselect(kodi.formatted(30422, name), labels,
                                          preselect=[i for i, feed in enumerate(kept) if feed['id'] in listed])
    if picked is None:
        return False
    wanted = {kept[i]['id'] for i in picked if i < len(kept)}
    if len(kept) in picked:
        feed_id = new_feed()
        if feed_id:
            wanted.add(feed_id)
    if wanted == listed:
        return False
    localfeeds.set_membership(channel_id, name, wanted)
    return True


def new_feed():
    """Ask a name and make an empty local feed; returns its id, or None when no name was given."""
    name = xbmcgui.Dialog().input(kodi.string(30423)).strip()
    return localfeeds.create(name) if name else None


def rename_feed(feed_id):
    """Ask a feed's new name. Returns whether it was renamed."""
    feed = localfeeds.get(feed_id)
    name = xbmcgui.Dialog().input(kodi.string(30423), feed['name'] if feed else '').strip()
    if not feed or not name or name == feed['name']:
        return False
    localfeeds.rename(feed_id, name)
    return True


def delete_feed(feed_id):
    """Delete a feed after asking. Returns whether it was deleted."""
    feed = localfeeds.get(feed_id)
    if not feed or not xbmcgui.Dialog().yesno(kodi.ADDON.getAddonInfo('name'), kodi.formatted(30425, feed['name'])):
        return False
    localfeeds.delete(feed_id)
    return True


def feed_plot(feed):
    """A local feed's plot: its channels' names, or how to add some."""
    if not feed['channels']:
        return kodi.string(30427)
    return ', '.join(channel['title'] for channel in feed['channels'][:40])


def import_local_subscriptions():
    """Ask for a Takeout export and add its channels to the local subscriptions. Returns how many were
    added."""
    path = xbmcgui.Dialog().browse(1, kodi.string(30286), 'files', '.zip|.csv')
    if not path:
        return 0
    try:
        found = localsubs.read_export(path)
    except localsubs.ExportError as exc:
        kodi.log_error('could not read %s as a Takeout export: %s' % (path, exc))
        _notify(kodi.string(30289), error=True)
        return 0
    added = localsubs.add(found)
    kodi.log('imported %d of the %d channels in %s' % (added, len(found), path))
    _notify(kodi.formatted(30287, added) if added else kodi.string(30288))
    return added


def import_v7_bookmarks(paths=None):
    """Bring version 7's bookmarks in (see v7bookmarks): channels into the local subscriptions, videos and playlists
    into the favourites, each once, and say how many were added. Returns (channels added, favourites added)."""
    paths = v7bookmarks.files() if paths is None else paths
    if not paths:
        _notify(kodi.string(30390))
        return 0, 0
    try:
        channels, entries = v7bookmarks.collect(paths)
    except sqlite3.Error as exc:
        kodi.log_error('could not read version 7 bookmarks: %s' % exc)
        _notify(kodi.string(30392), error=True)
        return 0, 0
    added_channels = localsubs.add(channels)
    added_favourites = sum(1 for entry in reversed(entries) if favourites.add(entry))  # keeps their order
    kodi.log('version 7 bookmarks: %d of %d channels and %d of %d favourites added'
             % (added_channels, len(channels), added_favourites, len(entries)))
    _notify(kodi.formatted(30391, added_channels, added_favourites))
    return added_channels, added_favourites


def _notify(message, error=False):
    xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), message,
                                  xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO, 4000)


def _own_folder_item(title):
    """A list item for a folder of the add-on's own among YouTube's rows. Kodi gives an overlay only to an item with
    video info, and some skins show a row's folder symbol by it (#1767)."""
    li = xbmcgui.ListItem(title, offscreen=True)
    li.getVideoInfoTag().setTitle(title)
    return li


def _give_overlay(li):
    """Give an entry that isn't a folder an overlay, as the rows around it have (see _own_folder_item), without Kodi
    taking it for a video (#1554): having no title, it isn't offered Play, Queue or Information, and with this play
    count Kodi 21 offers neither Mark as watched nor Mark as unwatched."""
    li.getVideoInfoTag().setPlaycount(NO_WATCHED_STATE)


def _refresh_entry():
    """'Refresh', on every listed item: loads the listing again from YouTube."""
    return kodi.string(30272), 'RunPlugin(%s)' % url_for('refresh')


def watch_later_entry(video_id, remove=False):
    """'Save to Watch later', or 'Remove from Watch later' for a video listed in it."""
    if remove:
        return kodi.string(30260), 'RunPlugin(%s)' % url_for('watch_later', v=video_id, remove=1)
    return kodi.string(30259), 'RunPlugin(%s)' % url_for('watch_later', v=video_id)


def save_to_playlist_entry(video_id):
    """'Save to playlist': pick which of the account's playlists hold the video."""
    return kodi.string(30277), 'RunPlugin(%s)' % url_for('playlist/save', v=video_id)


def remove_from_playlist_entry(entry):
    """'Remove from playlist', for a video listed in one of the account's own playlists (`entry` is the
    tile's playlist_entry)."""
    return kodi.string(30278), 'RunPlugin(%s)' % url_for('playlist/remove', list=entry['playlist_id'],
                                                          sv=entry['set_video_id'])


def choose_playlists(playlists):
    """Ask which playlists should hold the video, those holding it already ticked: the chosen ids, or None
    when cancelled."""
    picked = xbmcgui.Dialog().multiselect(kodi.string(30277), [p['title'] for p in playlists],
                                          preselect=[i for i, p in enumerate(playlists) if p['contains']])
    if picked is None:
        return None
    return {playlists[i]['id'] for i in picked}


def playlist_changes(playlists, chosen):
    """([ids to add the video to], [ids to take it off]) for the playlists ticked in `chosen`."""
    adds = [p['id'] for p in playlists if p['id'] in chosen and not p['contains']]
    removes = [p['id'] for p in playlists if p['contains'] and p['id'] not in chosen]
    return adds, removes


def _device_code_message(code):
    """Where to go and what code to enter, for the sign-in dialog."""
    url = code.get('verification_url') or 'youtube.com/activate'
    url = url.replace('https://', '').replace('http://', '').replace('www.', '')
    go_to = kodi.formatted(30110, url)
    return '%s\n[B][COLOR yellow]%s[/COLOR][/B]\n%s' % (go_to, code['user_code'], kodi.string(30111))


def url_for(route, **params):
    """plugin://<id>/<route>/?<params>. The slash before the query matters: Kodi files a played item's
    watched state and resume point under the URL up to the '?', with a slash added, and looks a listed
    item up the same way but without adding one, so a video listed as .../play?v=... never shows its
    progress or "Mark as watched"."""
    params = {k: v for k, v in params.items() if v not in (None, '')}
    if not params:
        return BASE_URL + route
    return BASE_URL + (route + '/' if route else '') + '?' + urllib.parse.urlencode(params)


ROUTES = {
    '': 'root',
    'browse': 'browse',
    'shelf': 'shelf',
    'page': 'page',
    'search': 'search',
    'search/new': 'search_new',
    'search/remove': 'search_remove',
    'channel/search': 'channel_search',
    'channel/search/new': 'channel_search_new',
    'channel/of': 'go_to_channel',
    'overlay/comments': 'overlay',
    'overlay/related': 'overlay',
    'overlay/chat': 'overlay',
    'related': 'related',
    'play': 'play',
    'clip': 'clip',
    'play_as': 'play_as',
    'play_playlist': 'play_playlist',
    'play_external': 'play_external',
    'play_kodi': 'play_kodi',
    'shorts': 'shorts',
    'details': 'details',
    'chapters': 'chapters',
    'comments': 'comments',
    'comments/read': 'read_comment',
    'rate': 'rate',
    'watch_later': 'watch_later',
    'playlist/save': 'playlist_save',
    'playlist/remove': 'playlist_remove',
    'playlist/unsave': 'playlist_unsave',
    'refresh': 'refresh',
    'subscribe': 'subscribe',
    'local': 'local_subscriptions',
    'local/import': 'local_import',
    'local/feed': 'local_feed',
    'subscriptions/all': 'all_subscriptions',
    'local/add': 'local_add',
    'local/remove': 'local_remove',
    'local/feeds/channel': 'local_feeds_channel',
    'local/feeds/new': 'local_feeds_new',
    'local/feeds/show': 'local_feeds_show',
    'local/feeds/rename': 'local_feeds_rename',
    'local/feeds/delete': 'local_feeds_delete',
    'favourites': 'favourites_list',
    'favourites/add': 'favourites_add',
    'favourites/remove': 'favourites_remove',
    'pin': 'pin',
    'unpin': 'unpin',
    'accounts': 'accounts_menu',
    'settings': 'open_settings',
    'account/sign_in': 'sign_in',
    'account/switch': 'switch_account',
    'account/sign_out': 'sign_out',
    'menu/customise': 'customise_menu',
    'menu/reset': 'reset_menu',
    'maintenance': 'maintenance',
    'import/v7': 'import_v7',
    'tv': 'tv_interface',
}


class Plugin(pages.Pages):
    def __init__(self, argv):
        parsed = urllib.parse.urlparse(argv[0])
        self.route = parsed.path.strip('/')
        self.handle = int(argv[1]) if len(argv) > 1 and argv[1].lstrip('-').isdigit() else -1
        query = argv[2][1:] if len(argv) > 2 and argv[2].startswith('?') else (argv[2] if len(argv) > 2 else '')
        self.params = dict(urllib.parse.parse_qsl(query))
        # What Kodi was asked to play or list, and whether to resume it (it then starts there itself).
        self.url = argv[0] + (argv[2] if len(argv) > 2 else '')
        self.kodi_resumes = len(argv) > 3 and argv[3] == 'resume:true'
        asked = (self.route, self.params)
        self.route, self.params = compat.translate(self.route, self.params, ROUTES)
        # A path the add-on doesn't make itself: a remote's (Kore, Yatse), a favourite's, a .strm file's.
        self.handed_over = (self.route, self.params) != asked
        super().__init__(InnerTube())
        self.banners = art.Banners()
        self.fanart = ''  # a channel page's banner, for everything listed on it
        self.show_fanart = kodi.setting_bool('content_fanart')
        self.dated = False  # a listed video's upload date is known, so sorting by date means something
        self.descriptions = descriptions.Descriptions()
        self.signed_in = None  # read when first needed (see _signed_in)
        self.subscriptions = None  # the account's channel ids, read when first needed (see _subscribed)
        self.local_ids = None  # the local subscriptions' channel ids, read when first needed (see _local)
        self.hidden_menu = None  # the video menu entries the menu_hidden setting leaves out (see _hidden_menu)
        self.favourite_keys = None  # the favourites' (kind, id), read when first needed (see _favourite_keys)
        self.external_player = None  # whether to offer an external player, found when first needed
        self.mode = None  # 'audio' or 'video' when a menu asked for that way (see play_as)

    def dispatch(self):
        name = ROUTES.get(self.route)
        if name is None:
            kodi.log('unknown route %s' % self.route)
            return self._end(False)
        handler = getattr(self, name)
        # When Kodi loses its navigation history (e.g. after playback) it builds a ".." path by
        # dropping the query string, e.g. plugin://.../browse/. Show the main menu instead of failing.
        required = {'browse': 'id', 'shelf': 'src', 'page': 'ctoken', 'related': 'v', 'play': 'v', 'play_as': 'v',
                    'play_playlist': 'list', 'play_external': 'v', 'play_kodi': 'v', 'pin': 'id', 'unpin': 'id',
                    'chapters': 'v', 'comments': 'v', 'rate': 'v', 'watch_later': 'v', 'playlist/save': 'v',
                    'playlist/remove': 'sv', 'playlist/unsave': 'list', 'subscribe': 'id', 'local/add': 'id',
                    'local/remove': 'id', 'maintenance': 'what', 'channel/search': 'q', 'channel/search/new': 'id',
                    'channel/of': 'v', 'favourites/add': 'id', 'favourites/remove': 'id', 'local/feeds/channel': 'id',
                    'local/feeds/show': 'id', 'local/feeds/rename': 'id', 'local/feeds/delete': 'id'}
        if self.route in required and not self.params.get(required[self.route]):
            kodi.log('route %s without %s, showing main menu' % (self.route, required[self.route]))
            handler = self.root
        try:
            handler()
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('InnerTube error on %s: %s' % (self.route, exc))
            self._notify(error_message(exc), error=True)
            self._end(False)
        except auth.AuthError:
            self._notify(kodi.string(30132), error=True)
            self._end(False)

    def _add_sort_methods(self, methods):
        for method in methods:
            xbmcplugin.addSortMethod(self.handle, method)

    def _end(self, succeeded=True, cache=False):
        if self.handle >= 0:
            xbmcplugin.endOfDirectory(self.handle, succeeded=succeeded, cacheToDisc=cache)

    @staticmethod
    def _notify(message, error=False):
        _notify(message, error)

    def _add(self, url, li, folder, menu=()):
        """List an item with its context menu and Refresh. The menu is set in one call: Kodi numbers the
        entries of each call from the first, so a second call would write over the first call's."""
        li.addContextMenuItems(list(menu) + [_refresh_entry()])
        xbmcplugin.addDirectoryItem(self.handle, url, li, isFolder=folder)

    def _opens_tv_interface(self):
        """True when launching the add-on should open the TV interface instead of listing the main menu. Only the
        add-on's own address counts: the fallback to the main menu (see dispatch) keeps its listing, and so does
        a read from outside a media window (a widget or a skin's shortcut picker), which needs the items."""
        return (self.route == '' and kodi.setting_bool('open_tv_on_launch')
                and not self._browsed_from_outside())

    def root(self):
        kodi.Cache.prune()
        self._maybe_whos_watching()
        if self._opens_tv_interface():
            return self.tv_interface()
        entries, channels = self.menu_entries()
        for entry in entries:
            self._add_menu_entry(entry)
        if kodi.setting_bool('show_channels'):
            if kodi.setting_bool('sort_subscriptions'):
                channels = sorted(channels, key=lambda e: e['title'].lower())
            for entry in channels:
                self._add_menu_entry(entry)
        if kodi.setting_bool('show_tv_interface'):
            self._add_tv_interface_entry()
        if kodi.setting_bool('show_accounts'):
            self._add_accounts_entry()
        if kodi.setting_bool('show_settings'):
            self._add_settings_entry()
        xbmcplugin.setContent(self.handle, 'files')
        self._add_sort_methods(_sort_methods([], False))
        self._end()

    def _add_tv_interface_entry(self):
        li = xbmcgui.ListItem(kodi.string(30167), offscreen=True)
        relay.set_art(li, {'icon': icons.TV_INTERFACE, 'thumb': icons.TV_INTERFACE})
        # Opens a window rather than listing anything, so not a folder (see _add_accounts_entry).
        self._add(url_for('tv'), li, self._browsed_from_outside())

    def _add_accounts_entry(self):
        _, account = auth.active_account()
        li = xbmcgui.ListItem(kodi.string(30108), offscreen=True)
        # No video info tag: on a non-folder it makes Kodi treat the entry as a video (Mark as watched, Play).
        li.setLabel2(account.get('name') or '' if account else kodi.string(30123))
        relay.set_art(li, {'icon': icons.media('user.png'), 'thumb': icons.media('user.png')})
        # Only opens a dialog: as a folder its failed listing made Kodi leave the add-on (and re-run it on Back).
        self._add(url_for('accounts'), li, self._browsed_from_outside())

    def _add_settings_entry(self):
        li = xbmcgui.ListItem(xbmc.getLocalizedString(5), offscreen=True)
        relay.set_art(li, {'icon': icons.SETTINGS, 'thumb': icons.SETTINGS})
        # Opens the add-on's settings rather than listing anything, so not a folder (see _add_accounts_entry).
        self._add(url_for('settings'), li, self._browsed_from_outside())

    def open_settings(self):
        kodi.ADDON.openSettings()
        self._end(False)

    @staticmethod
    def _browsed_from_outside():
        """True when the menu is read from outside a media window, e.g. by a skin's shortcut picker or a
        home widget. Those only offer folders, so the window-opening entries are listed as folders there;
        opened from a shortcut (ActivateWindow(...,return)) their failed listing just goes back."""
        return not xbmc.getCondVisibility('Window.IsMedia')

    def _add_menu_entry(self, entry):
        target = entry['target']
        if entry['id'] == 'search':
            url = url_for('search')
            default = 'DefaultAddonsSearch.png'
        elif entry['id'] == 'shorts':
            url = url_for('shorts', params=target.get('params'))
            default = 'DefaultVideo.png'
        elif target['type'] == 'browse':
            url = url_for('browse', id=target['browse_id'], params=target.get('params'), tabs=target.get('tabs'),
                          title=entry['title'])
            default = 'DefaultFolder.png'
        elif target['type'] == 'local':
            url = url_for('local')
            default = 'DefaultFolder.png'
        elif target['type'] == 'all_subscriptions':
            url = url_for('subscriptions/all')
            default = 'DefaultFolder.png'
        elif target['type'] == 'local_feed':
            url = url_for('local/feeds/show', id=target['feed'])
            default = 'DefaultFolder.png'
        elif target['type'] == 'favourites':
            url = url_for('favourites')
            default = 'DefaultFolder.png'
        else:
            return
        li = xbmcgui.ListItem(entry['title'], offscreen=True)
        thumb = entry.get('thumb') or icons.menu_entry(entry, default)
        relay.set_art(li, {'icon': thumb, 'thumb': thumb})
        menu = []
        if entry.get('pinned'):
            menu.append((kodi.string(30107), 'RunPlugin(%s)' % url_for('unpin', id=entry['id'])))
        elif target['type'] == 'browse' and (target.get('browse_id') or '').startswith('UC'):
            menu.append((kodi.string(30106), 'RunPlugin(%s)' % url_for(
                'pin', id=entry['id'], title=entry['title'], thumb=entry.get('thumb'))))
        menu.append((kodi.string(30011), 'RunPlugin(%s)' % url_for('menu/customise')))
        # Shorts starts playback rather than listing anything: as a folder its failed listing made Kodi
        # leave the add-on, so run it as a script.
        self._add(url, li, entry['id'] != 'shorts', menu)

    def _maybe_whos_watching(self):
        if not kodi.setting_bool('whos_watching') or not auth.accounts():
            return
        window = xbmcgui.Window(10000)
        if window.getProperty('youtube.whos_watching'):
            return
        window.setProperty('youtube.whos_watching', '1')
        self._choose_account(kodi.string(30114), allow_add=False)

    def browse(self):
        browse_id = self.params.get('id')
        if is_mix(browse_id[2:]):
            playlist_id = browse_id[2:]
            items, token = self._mix_items(playlist_id, self.params.get('ctoken'))
            items, token = self._more_pages('next', items, token,
                                            lambda page: self._mix_batch(page, playlist_id))
            self._render_items(items, browse_id=browse_id)
            if token:
                self._add_next_url(url_for('browse', id=browse_id, ctoken=token, title=self.params.get('title'),
                                           n=self._page_number() + 1))
            self._finish_listing(items)
            return
        desc = {'ep': 'browse', 'id': browse_id, 'params': self.params.get('params')}
        if browse_id == icons.YOUR_VIDEOS and not self._lists_anything(desc):
            return self._your_channels_uploads(desc)
        self.render(desc, browse_id=browse_id)
        return None

    def _lists_anything(self, desc):
        return any(shelf['items'] for shelf in pages.visible_shelves(parser.parse_page(self.fetch(desc))))

    def _your_channels_uploads(self, your_videos):
        """Your videos when YouTube's My videos page lists none (its TV client answers "Videos you upload to YouTube
        will appear here" even for an account with uploads, #1666): the account's own channel's Uploads playlist,
        which holds all of its uploads, Shorts and live streams too (#1732), else the Videos row of its channel page,
        a page at a time. YouTube's message stays when the channel has neither."""
        channel_id = self._own_channel_id()
        if not channel_id:
            kodi.log('Your videos: no own channel')
            return self.render(your_videos, browse_id=icons.YOUR_VIDEOS)
        uploads = {'ep': 'browse', 'id': uploads_playlist(channel_id)}
        if self._lists_anything(uploads):
            return self.render(uploads, browse_id=uploads['id'])
        kodi.log('Your videos: nothing in the own channel\'s Uploads playlist, listing its page\'s Videos row')
        if self._render_videos_row(channel_id):
            return None
        kodi.log('Your videos: no videos in the own channel\'s Uploads playlist or on its page')
        return self.render(your_videos, browse_id=icons.YOUR_VIDEOS)

    def _render_videos_row(self, channel_id):
        """List the Videos row of a channel's page, a page at a time; False when the page has none."""
        desc = {'ep': 'browse', 'id': channel_id}
        row = pages.videos_row(pages.visible_shelves(parser.parse_page(self.fetch(desc))), channel_id)
        if not row:
            return False
        items, token = self._more_pages('browse', row['items'], row['continuation'])
        self._render_items(items, browse_id=channel_id)
        if token:
            self._add_next('browse', token, channel_id)
        self._finish_listing(items)
        return True

    def _own_channel_id(self):
        """The signed-in account's channel, or None: as its Playlists page gives it (see own_channel), else from
        the handle of the identity signed in (see _own_channel_by_handle)."""
        page = parser.parse_page(self.fetch({'ep': 'browse', 'id': PLAYLISTS_PAGE}))
        channel_id = own_channel([item for shelf in page['shelves'] for item in shelf['items']])
        return channel_id or self._own_channel_by_handle()

    def _own_channel_by_handle(self):
        """The signed-in identity's channel from its handle, when the Playlists page names none: with a Brand
        Account, Watch later and Liked videos may not carry the brand's channel (#1666)."""
        handle = self.api.own_channel_handle()
        channel_id = self.api.resolve_channel(handle) if handle else None
        kodi.log('Your videos: the Playlists page names no own channel; by handle: %s'
                 % ('found' if channel_id else 'resolved none' if handle else 'no handle'))
        return channel_id

    def _mix_items(self, playlist_id, token=None):
        """A Mix (RD...) is generated per viewer and has no playlist page: browse VLRD... is rejected.
        The TV app lists it in the watch-next panel instead, so take the items that belong to it.
        Returns (items, continuation token for the next batch or None)."""
        desc = {'ep': 'next', 'ctoken': token} if token else {'ep': 'next', 'list': playlist_id}
        return self._mix_batch(parser.parse_page(self.fetch(desc)), playlist_id)

    @staticmethod
    def _mix_batch(page, playlist_id):
        for shelf in page['shelves']:
            items = [i for i in shelf['items']
                     if i['kind'] == 'video' and i['target'].get('playlist_id') == playlist_id]
            if items:
                return items, shelf['continuation']
        return [], None

    def _pages_per_listing(self):
        return min(max(kodi.setting_int('pages_per_listing') or 1, 1), 5)

    def _page_number(self):
        try:
            return int(self.params.get('n') or 1)
        except ValueError:
            return 1

    def _more_pages(self, ep, items, token, batch=None, count=None):
        """Follow the continuation until the listing holds `count` pages (pages_per_listing unless
        given), so each listing is longer and needs fewer Next page clicks. Returns (items, token for
        the page after)."""
        batch = batch or pages.list_batch
        seen = {i.get('id') for i in items if i.get('id')}
        for _ in range((count or self._pages_per_listing()) - 1):
            if not token:
                break
            try:
                more, next_token = batch(parser.parse_page(self.fetch({'ep': ep, 'ctoken': token})))
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('stopped loading more pages: %s' % exc)  # keep what loaded, page on from here
                break
            # Pages can overlap where they meet.
            fresh = [i for i in more if not i.get('id') or i['id'] not in seen]
            seen.update(i['id'] for i in fresh if i.get('id'))
            items = items + fresh
            token = next_token if next_token != token and not pages.repeated(more, fresh) else None
        return items, token

    def _more_rows(self, ep, token, titles):
        """Add the rows of the next few pages as folders too. A page of rows (Home, the topic pages)
        holds only three or four of them. Returns the token for the page after, or None."""
        for _ in range(max(self._pages_per_listing(), ROW_PAGES) - 1):
            if not token:
                break
            desc = {'ep': ep, 'ctoken': token}
            try:
                page = parser.parse_page(self.fetch(desc))
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('stopped loading more rows: %s' % exc)  # keep what loaded, page on from here
                break
            for index, shelf in enumerate(pages.visible_shelves(page)):
                if shelf['title'] and shelf['title'] in titles:
                    continue  # a row repeated where pages meet
                titles.add(shelf['title'])
                self._add_shelf_folder(desc, index, shelf)
            token = page['continuation'] if page['continuation'] != token else None
        return token

    def page(self):
        """A continuation page: ?ep=browse|search|next&ctoken=..."""
        desc = {'ep': self.params['ep'], 'ctoken': self.params['ctoken']}
        self.render(desc, browse_id=self.params.get('bid'))

    def shelf(self):
        desc = json.loads(self.params['src'])
        page = parser.parse_page(self.fetch(desc))
        shelves = pages.visible_shelves(page)
        index = int(self.params.get('i', 0))
        if index >= len(shelves):
            return self._end(False)
        shelf = shelves[index]
        self._use_channel_fanart(desc.get('id'), page['header'])
        items, token = self._more_pages(desc['ep'], shelf['items'], shelf['continuation'])
        self._render_items(items, browse_id=desc.get('id'))
        if token:
            self._add_next(desc['ep'], token, desc.get('id'))
        self._finish_listing(items)

    def related(self):
        """A video's related videos as one list. The watch page offers them in rows of three, a page of
        about 30 at a time, so several pages are loaded at once; a Next page item continues from there."""
        video_id = self.params['v']
        token = self.params.get('ctoken')
        desc = {'ep': 'next', 'ctoken': token} if token else {'ep': 'next', 'v': video_id}
        items, token = _related_batch(parser.parse_page(self.fetch(desc)))
        items, token = self._more_pages('next', items, token, batch=_related_batch,
                                        count=max(self._pages_per_listing(), RELATED_PAGES))
        self._render_items(items)
        if token:
            self._add_next_url(url_for('related', v=video_id, ctoken=token, n=self._page_number() + 1))
        self._finish_listing(items)

    def render(self, desc, browse_id=None):
        page = parser.parse_page(self.fetch(desc))
        self._use_channel_fanart(browse_id, page['header'])
        shelves = self._listing_shelves(desc, page)
        channel_page = self._is_channel_page(desc, shelves, browse_id)
        if page['header'] and not channel_page:  # a channel's goes with its other rows (see _channel_side_rows)
            self._add_header(page['header'], header_playlist(browse_id))
        if browse_id == 'FElibrary' and not desc.get('ctoken') and self._signed_in():
            self._add_your_videos()
        tabs = page['tabs']
        if tabs and self.params.get('tabs'):
            return self._render_tabs(tabs)
        if len(tabs) > 2 and not desc.get('params'):
            # Like the TV app: show the selected tab ("All") and put the other tabs in one folder.
            self._add_channels_folder([t for t in tabs if not t.get('selected')], browse_id, desc.get('params'))
        if pages.is_feed(browse_id):
            shelves = self._main_rows(desc, page, pages.split_feed(shelves))
        elif desc['ep'] == 'search':
            shelves = self._main_rows(desc, page, pages.split_search(shelves))
        elif channel_page:
            main, side = pages.split_channel(shelves, browse_id)
            if self.params.get('rows'):
                return self._render_channel_rows(desc, page, side)
            # A channel opens on its uploads, what it lists above them (its name, Search this channel and its other
            # rows) shown above them, in one folder or left out.
            shelves = self._main_rows(desc, page, (main, self._channel_side_rows(page, side, browse_id)))
        rendered = self._render_shelves(desc, page, shelves, browse_id)
        if not tabs and not shelves and not page['header']:
            self._notify(self._empty_message(page, browse_id))
        self._finish_listing(rendered or [{'kind': 'folder'}])

    def _render_tabs(self, tabs):
        """The secondary navigation on its own (e.g. every subscribed channel)."""
        tabs = [t for t in tabs if not t.get('selected')]
        if kodi.setting_bool('sort_subscriptions'):
            tabs = sorted(tabs, key=lambda t: t['title'].lower())
        self.banners.fetch_batch([channel_of(tab) for tab in tabs])
        for tab in tabs:
            self._add_folder_item(channel_page_tab(tab))
        self._finish_listing([{'kind': 'folder'}])

    def _add_your_videos(self):
        """Your videos, first in Library: the account's own uploads, private and unlisted ones too (YouTube's
        My videos page, FEmy_videos). The TV app's Library has no row for them. It can go in the main menu."""
        label = kodi.string(30331)
        li = _own_folder_item(label)
        relay.set_art(li, {'icon': icons.media('new_uploads.png'), 'thumb': icons.media('new_uploads.png')})
        # Listed first, but not kept at the top: sorting by name sorts it with the others (#1740).
        menu = [(kodi.string(30106), 'RunPlugin(%s)' % url_for('pin', id=icons.YOUR_VIDEOS, title=label, label=30331))]
        self._add(url_for('browse', id=icons.YOUR_VIDEOS, title=label), li, True, menu)

    def _add_channels_folder(self, others, browse_id, params):
        label = kodi.string(30134)
        li = xbmcgui.ListItem('[B]%s[/B] (%d)' % (label, len(others)), offscreen=True)
        relay.set_art(li, {'icon': icons.media('channels.png'), 'thumb': icons.media('channels.png')})
        li.getVideoInfoTag().setPlot(', '.join(t['title'] for t in others[:40]))
        li.setProperty('SpecialSort', 'top')
        menu = []
        if browse_id == 'FEsubscriptions' and not params:
            # The subscribed channels can go in the main menu, apart from the Subscriptions feed.
            menu.append((kodi.string(30106), 'RunPlugin(%s)' % url_for(
                'pin', id=icons.SUBSCRIBED_CHANNELS, browse=browse_id, tabs=1, title=label, label=30134)))
        self._add(url_for('browse', id=browse_id, params=params, tabs=1), li, True, menu)

    def _is_channel_page(self, desc, shelves, browse_id):
        """Whether this is a channel's own page, opening on its uploads (its Videos row), rather than a feed, search
        results or a continuation."""
        return (not pages.is_feed(browse_id) and desc['ep'] != 'search' and not desc.get('ctoken')
                and bool(pages.videos_row(shelves, browse_id)))

    def _channel_side_rows(self, page, side, browse_id):
        """The channel's other rows to list as folders above its uploads, as the channel_rows setting says: all of
        them, below its name entry and Search this channel (see _add_channel_extras); none, with one More from this
        channel folder holding all of those in their place; or none at all, the page then listing only its videos
        (Search this channel is in their menus, see channel_search_in_menus)."""
        mode = kodi.setting_int('channel_rows')
        if mode == CHANNEL_ROWS_SHOW:
            self._add_channel_extras(page['header'], browse_id)
            return side
        if mode == CHANNEL_ROWS_GROUP and (side or page['header'] or not kodi.setting_bool(HIDE_CHANNEL_SEARCH)):
            self._add_more_from_channel(side, browse_id)
        return []

    def _add_channel_extras(self, header, browse_id):
        """What a channel lists above its rows: its name entry (its details) and Search this channel, unless the
        hide_channel_search setting moves that to the videos' menus."""
        if header:
            self._add_header(header, header_playlist(browse_id))
        if not kodi.setting_bool(HIDE_CHANNEL_SEARCH):
            self._add_channel_search(browse_id)

    def _add_more_from_channel(self, side, browse_id):
        """One folder at the top holding the channel's other rows (see _render_channel_rows)."""
        label = kodi.string(30327)
        li = xbmcgui.ListItem('%s (%d)' % (label, len(side)), offscreen=True)
        relay.set_art(li, {'icon': 'DefaultFolder.png'})
        li.getVideoInfoTag().setPlot('\n'.join('• ' + (s['title'] or kodi.string(30133)) for s in side))
        li.setProperty('SpecialSort', 'top')
        self._add(url_for('browse', id=browse_id, rows=1, title=self.params.get('title')), li, True)

    def _playlists_page_items(self, items, own):
        """The playlists to list on the account's Playlists page: one of the Owned and Saved folders' halves when
        opened from one (?own=1 or 0); otherwise every playlist, those folders first as the playlists_page
        setting says, or only the folders."""
        owned, saved = split_own_playlists(items, own)
        if self.params.get('own') is not None:
            return owned if self.params['own'] == '1' else saved
        mode = kodi.setting_int('playlists_page')
        if mode == PLAYLISTS_ALL or self.params.get('ctoken'):
            return items
        self._add_own_playlists_folder(30341, 1, owned)
        self._add_own_playlists_folder(30342, 0, saved)
        return items if mode == PLAYLISTS_FOLDERS_ABOVE else []

    def _add_own_playlists_folder(self, label_id, own, playlists):
        """The Owned or Saved folder at the top of the account's Playlists page."""
        label = kodi.string(label_id)
        li = xbmcgui.ListItem('%s (%d)' % (label, len(playlists)), offscreen=True)
        relay.set_art(li, {'icon': icons.media('playlist.png'), 'thumb': icons.media('playlist.png')})
        li.getVideoInfoTag().setPlot('\n'.join('• ' + p['title'] for p in playlists[:40]))
        li.setProperty('SpecialSort', 'top')
        self._add(url_for('browse', id=PLAYLISTS_PAGE, own=own, title=label), li, True)

    def _render_channel_rows(self, desc, page, side):
        """The More from this channel folder: the channel's name entry and Search this channel, then its other rows,
        each a folder."""
        self._add_channel_extras(page['header'], desc['id'])
        visible = pages.visible_shelves(page)
        for shelf in side:
            self._add_shelf_folder(desc, visible.index(shelf), shelf)
        self._finish_listing([{'kind': 'folder'}])

    def _main_rows(self, desc, page, split):
        """The rows to list as one list (a feed's newest uploads, search results, a channel's uploads),
        from split = (main rows, side rows). The side rows (Most relevant, Shorts) become folders at the
        top, on the first page only."""
        main, side = split
        if not desc.get('ctoken'):
            visible = pages.visible_shelves(page)
            for shelf in side:
                self._add_shelf_folder(desc, visible.index(shelf), shelf, top=True)
        return main

    @staticmethod
    def _listing_shelves(desc, page):
        """The rows to show: on a continuation page, only those it continues."""
        shelves = pages.visible_shelves(page)
        if desc.get('ctoken'):
            continued = pages.continued_rows(page)
            shelves = [s for s in shelves if s in continued]
        return shelves

    @staticmethod
    def _flatten_shelves(shelves):
        """Whether to list every row's items as one list rather than a folder per row. Untitled rows
        (the Subscriptions feed, a channel's uploads) read better as one list."""
        if len(shelves) == 1:
            return True
        untitled = sum(1 for s in shelves if not s['title'])
        return bool(shelves) and (not kodi.setting_bool('shelves_as_folders') or untitled * 2 >= len(shelves))

    def _render_shelves(self, desc, page, shelves, browse_id):
        """List the rows; returns the items listed when they were flattened into one list."""
        if self._flatten_shelves(shelves):
            # One list; with search's extra rows flattened in, the results shelf is the one that pages.
            items, token = self._more_pages(desc['ep'], [i for s in shelves for i in s['items']],
                                            pages.paged_token(shelves, page))
            rendered = self._render_items(items, browse_id=browse_id)
        else:
            for index, shelf in enumerate(shelves):
                self._add_shelf_folder(desc, index, shelf)
            # Rows as folders: the continuation brings more rows, not more items.
            token = page['continuation'] and self._more_rows(desc['ep'], page['continuation'],
                                                             {s['title'] for s in shelves})
            rendered = []
        if token:
            self._add_next(desc['ep'], token, browse_id)
        return rendered

    def _empty_message(self, page, browse_id):
        """YouTube's own words for an empty page, else why it's empty."""
        if page.get('message'):
            return page['message']
        if (browse_id or '').startswith('FE') and not self.api.signed_in():
            return kodi.string(30125)
        return kodi.string(30124)

    def _finish_listing(self, items):
        videos = sum(1 for i in items if i.get('kind') == 'video')
        # 'videos' keeps skins on 16:9 layouts; 'movies' puts the thumbnails in 2:3 poster frames.
        xbmcplugin.setContent(self.handle, 'videos' if videos and videos >= len(items) / 2 else 'files')
        self._add_sort_methods(_sort_methods(items, self.dated))
        self._end()

    def _add_next(self, ep, token, browse_id=None):
        self._add_next_url(url_for('page', ep=ep, ctoken=token, bid=browse_id, n=self._page_number() + 1))

    def _add_next_url(self, url):
        """The Next page item, numbered so it's clear how far in the listing is."""
        number = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get('n', ['2'])[0]
        li = _own_folder_item('%s (%s)' % (kodi.string(30102), number))
        relay.set_art(li, {'icon': 'DefaultFolder.png'})
        li.setProperty('SpecialSort', 'bottom')
        self._add(url, li, True)

    def _add_shelf_folder(self, desc, index, shelf, top=False):
        title = shelf['title'] or kodi.string(30133) or shelf['items'][0]['title']
        li = xbmcgui.ListItem(title, offscreen=True)
        if top:
            li.setProperty('SpecialSort', 'top')
        first = shelf['items'][0]
        art = first.get('thumb') or 'DefaultFolder.png'
        self._set_art(li, {'icon': 'DefaultFolder.png', 'thumb': art, 'fanart': self.fanart or art})
        tag = li.getVideoInfoTag()
        tag.setTitle(title)
        tag.setPlot('\n'.join('• ' + i['title'] for i in shelf['items'][:12]))
        endpoint = shelf.get('endpoint') or {}
        page = _shelf_page(desc, shelf)
        menu = []
        if page:
            browse_id, params = page
            url = url_for('browse', id=browse_id, params=params, title=title)
            # A row with a page of its own (Library's Liked videos, Watch later, History) can go in the main menu,
            # without a picture: its first video's says nothing about the row, and the menu has icons for these.
            # A row YouTube gave no title is named by the add-on ("Featured"): the pin keeps the string's id, so
            # the main menu names it in the add-on's language of the moment.
            menu.append((kodi.string(30106), 'RunPlugin(%s)' % url_for(
                'pin', id=browse_id, params=params, title=title, label=None if shelf['title'] else 30133)))
        elif endpoint.get('type') == 'search' and endpoint.get('query'):
            url = url_for('search', q=endpoint['query'], params=endpoint.get('params'))
        else:
            url = url_for('shelf', src=json.dumps(desc, sort_keys=True), i=index)
        self._add(url, li, True, menu)

    def _add_header(self, header, playlist_id=None):
        li = xbmcgui.ListItem('[B]%s[/B]' % header['title'], offscreen=True)
        tag = li.getVideoInfoTag()
        tag.setTitle(header['title'])
        tag.setPlot('\n\n'.join(line for line in header['plot_lines'] if line))
        art = {'thumb': header.get('thumb'), 'icon': header.get('thumb'),
               'fanart': header.get('fanart') or header.get('thumb')}
        self._set_art(li, {k: v for k, v in art.items() if v})
        li.setProperty('SpecialSort', 'top')
        li.setProperty('IsPlayable', 'false')
        self._add(url_for('details', header=json.dumps({'title': header['title'], 'plot': tag.getPlot(),
                                                        'thumb': header.get('thumb'),
                                                        'fanart': header.get('fanart')}),
                          list=playlist_id), li, False)

    def _render_items(self, items, browse_id=None):
        hide_shorts = kodi.setting_bool('hide_shorts')
        keep = pages.item_filter(browse_id)
        threshold = pages.watched_threshold()
        own = own_channel(items)
        if browse_id == PLAYLISTS_PAGE:
            items = self._playlists_page_items(items, own)
        self._prefetch(items, hide_shorts)
        shown = []
        for item in items:
            if not keep(item):
                continue
            if item['kind'] == 'video':
                self._add_video(item, threshold)
            else:
                self._add_folder_item(item, own)
            shown.append(item)
        return shown

    def _prefetch(self, items, hide_shorts):
        """Before anything is drawn: the banners of channels not seen before and, when turned on, the
        descriptions of listed videos, all looked up at once and in parallel."""
        banner_lookup = self._start_banner_lookup([channel_of(item) for item in items])
        if describe.enabled():
            self._fetch_descriptions(items, hide_shorts)
        if banner_lookup:
            banner_lookup.join()
        if self.show_fanart and not self.fanart:
            self._fetch_banners_named_by_descriptions(items)

    def _start_banner_lookup(self, channels):
        """Look up unknown channels' banners in the background. Returns the thread, or None when there's
        nothing to look up or a channel page's own banner already covers everything."""
        if not self.show_fanart or self.fanart or not self.banners.unknown(channels):
            return None
        lookup = threading.Thread(target=self.banners.fetch_all, args=(channels,), name='youtube-art')
        lookup.start()
        return lookup

    def _fetch_descriptions(self, items, hide_shorts):
        """Read the watch pages (and upload dates) of listed videos not read yet. Upcoming streams have
        nothing to read, and hidden Shorts aren't shown."""
        wanted = [video_id_of(item) for item in items
                  if item['kind'] == 'video' and not item.get('upcoming') and not (hide_shorts and item['short'])]
        missing = [v for v in wanted if v and describe.wanted(self.descriptions.get(v))]
        if missing:
            describe.fetch_all(missing, self.descriptions)

    def _fetch_banners_named_by_descriptions(self, items):
        """Some tiles (Home's rows) don't name their channel; the watch pages just read do ('c')."""
        named = [(self.descriptions.get(video_id_of(item)) or {}).get('c')
                 for item in items if item['kind'] == 'video' and not item.get('channel_id')]
        if self.banners.unknown(named):
            self.banners.fetch_all(named)

    def _set_art(self, li, art):
        """Set a listed item's art; without content fanart, the skin shows the add-on's own instead."""
        if not self.show_fanart:
            art = {kind: address for kind, address in art.items() if kind != 'fanart'}
        relay.set_art(li, art)

    def _use_channel_fanart(self, browse_id, header):
        """On a channel's pages, its banner is the fanart for everything listed."""
        if not (browse_id or '').startswith('UC'):
            return
        if header and header['kind'] == 'channel':
            self.banners.remember(browse_id, header.get('fanart'), header.get('thumb'))
        self.fanart = self.banners.get(browse_id)

    def _channel_fanart(self, channel_id):
        return self.fanart or self.banners.get(channel_id)

    def _add_video(self, item, threshold):
        video_id = video_id_of(item)
        if not video_id:
            return
        known = self.descriptions.get(video_id)
        channel_id = item['channel_id'] or (known or {}).get('c')
        li = xbmcgui.ListItem(video_label(item), offscreen=True)
        _set_video_tag(li.getVideoInfoTag(), item, known, threshold)
        uploaded = _upload_stamp(known)
        if uploaded:
            li.setDateTime(uploaded)  # what Kodi's Date sort orders by
            self.dated = True
        self._set_art(li, {'thumb': item['thumb'], 'icon': item['thumb'],
                   'fanart': self._channel_fanart(channel_id) or item['thumb'], 'landscape': item['thumb']})
        li.setProperty('IsPlayable', 'true')
        li.setProperty('youtube.video_id', video_id)
        set_properties(li, fact_properties(item, known))
        in_watch_later = watchlater.tile_listed(item, self.params.get('id') or self.params.get('bid'))
        menu = _video_menu(item, video_id, channel_id, self._signed_in(), in_watch_later, self._subscribed(),
                           self._local(), self._external_player(), offers_kodi_player(), self._hidden_menu(),
                           self._favourite_keys())
        if channel_id and channel_search_in_menus():
            menu.append(channel_search_entry(channel_id, item['channel']))
        self._add(url_for('play', v=video_id, wl=1 if in_watch_later else None), li, False, menu)

    def _add_folder_item(self, item, own=None):
        url = _folder_url(item)
        if not url:
            return
        li = xbmcgui.ListItem(item['title'], offscreen=True)
        tag = li.getVideoInfoTag()
        tag.setTitle(item['title'])
        tag.setPlot(_folder_plot(item))
        thumb = item.get('thumb') or 'DefaultFolder.png'
        self._set_art(li, {'thumb': thumb, 'icon': thumb,
                   'fanart': self._channel_fanart(channel_of(item)) or item.get('thumb') or ''})
        self._add(url, li, True, _folder_menu(item, self._subscribed(), self._local(), own, self._favourite_keys(),
                                              hidden_channel_menu_entries()))

    def search(self):
        query = self.params.get('q')
        if query:
            if not self.params.get('params'):  # refinements like "Recently uploaded" aren't the user's searches
                self._remember_search(query)
            self.render({'ep': 'search', 'q': query, 'params': self.params.get('params')})
            return
        li = xbmcgui.ListItem('[B]%s[/B]' % kodi.string(30101), offscreen=True)
        relay.set_art(li, {'icon': icons.media('new_search.png'), 'thumb': icons.media('new_search.png')})
        # Not a folder: Kodi runs it as a script, so the Container.Update to the results isn't
        # undone by Kodi going back from a failed folder.
        self._add(url_for('search/new'), li, False)
        for past in self._searches():
            li = xbmcgui.ListItem(past, offscreen=True)
            relay.set_art(li, {'icon': icons.media('search.png'), 'thumb': icons.media('search.png')})
            self._add(url_for('search', q=past), li, True,
                      [(kodi.string(30128), 'RunPlugin(%s)' % url_for('search/remove', q=past))])
        self._add_sort_methods(_sort_methods([], False))
        self._end()

    def search_new(self):
        query = xbmcgui.Dialog().input(kodi.string(30100))
        self._end(False)
        if query:
            xbmc.executebuiltin('Container.Update(%s)' % url_for('search', q=query))

    def search_remove(self):
        self._forget_search(self.params.get('q'))
        xbmc.executebuiltin('Container.Refresh')

    def _add_channel_search(self, channel_id):
        """Search this channel, at the top of a channel's page."""
        li = xbmcgui.ListItem('[B]%s[/B]' % kodi.string(30343), offscreen=True)
        _give_overlay(li)
        relay.set_art(li, {'icon': icons.media('new_search.png'), 'thumb': icons.media('new_search.png')})
        li.setProperty('SpecialSort', 'top')
        # Not a folder, as New search isn't: Kodi runs it as a script, so it can ask for the query.
        self._add(url_for('channel/search/new', id=channel_id, title=self.params.get('title')), li, False)

    def go_to_channel(self):
        """Go to channel for a video whose tile named no channel id: read from its watch page now, then opened."""
        channel_id = describe.video_channel(self.params['v'], self.descriptions)
        if not channel_id:
            return self._notify(kodi.string(30366), error=True)
        xbmc.executebuiltin('Container.Update(%s)' % url_for('browse', id=channel_id, title=self.params.get('title')))
        return None

    def channel_search_new(self):
        query = xbmcgui.Dialog().input(kodi.string(30343))
        self._end(False)
        if query:
            xbmc.executebuiltin('Container.Update(%s)' % url_for(
                'channel/search', id=self.params['id'], q=query, title=self.params.get('title')))

    def channel_search(self):
        """One channel's videos that match the query, a page at a time (about 30)."""
        channel_id = self.params.get('id')
        page = parser.parse_channel_search(self.fetch(
            {'ep': 'channel_search', 'id': channel_id, 'q': self.params['q'], 'ctoken': self.params.get('ctoken')}))
        self._use_channel_fanart(channel_id, None)
        items = self._render_items(page['items'], browse_id=channel_id)
        if page['continuation']:
            self._add_next_url(url_for('channel/search', id=channel_id, q=self.params['q'], ctoken=page['continuation'],
                                       title=self.params.get('title'), n=self._page_number() + 1))
        if not page['items']:
            self._notify(page['message'] or kodi.string(30124))
        self._finish_listing(items or [{'kind': 'folder'}])

    def play_as(self):
        """Play a video as audio or with video (mode=audio|video) from where it was left off. It plays the
        listed URL, so it shares the video's resume point; the mode goes beside it (see playback)."""
        video_id = self.params['v']
        playback.request_mode(video_id, 'audio' if self.params.get('mode') == 'audio' else 'video')
        xbmc.executebuiltin('PlayMedia(%s,resume)' % url_for('play', v=video_id))

    def _external_player(self):
        """Whether videos' menus offer an external player, found once per listing."""
        if self.external_player is None:
            self.external_player = offers_external_player()
        return self.external_player

    def play_external(self):
        """Play with an external player, from the video's YouTube address."""
        player = external.choose(external.players())
        if player:
            external.play(self.params['v'], player)

    def play_kodi(self):
        """Play in Kodi's own player, with the add-on's own stream (kodi=1 keeps play from handing the
        external default player the YouTube address)."""
        external.play_with_kodi(url_for('play', v=self.params['v'], kodi=1))

    def clip(self):
        """A clip (youtube.com/clip/<id>, see clips.py): its video from the clip's start, stopped at its end."""
        found = self.api.clip(self.params['id'])
        if not found:
            kodi.log('no clip %s' % self.params['id'])
            return self._fail_resolve(kodi.string(30120))
        video_id, start, end = found
        clips.request_end(video_id, end)
        self.params = dict(self.params, v=video_id, t='%.3f' % start)
        return self.play()

    def play(self):
        video_id = self.params['v']
        if kodi.setting_bool('external_default') and not self.params.get('kodi'):
            return self._resolve_for_external_player(video_id)
        self.mode = playback.take_mode(video_id)
        player_url = None
        try:
            resp, client = self.api.player(video_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('no streams for %s: %s' % (video_id, exc))
            resp, player_url = self._tv_fallback(video_id)
            if resp is None:
                return self._fail_resolve(_player_error_message(exc))
            client = TV
        live = _is_live(resp)
        # The TV player's streams play only through inputstream.sabr, whatever the SABR playback setting.
        sabr_wanted = player_url is not None or self._wants_sabr(live)
        if sabr_wanted and client is not TV:
            resp, client = self._sabr_response(video_id, resp, client, live)
        li = self._sabr_item(video_id, resp, client, player_url) if sabr_wanted else None
        if li is None and live and client is not TV:
            resp, client = self._muxed_live(video_id, resp, client)
        if li is None and player_url is None:
            li = self._adaptive_item(video_id, resp, client, live)
        if li is None and player_url is None and not live:
            li = self._hls_item(video_id, resp)
        if li is False:  # the viewer cancelled the choice of quality
            xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem(offscreen=True))
            return None
        if li is None:
            return self._fail_resolve(kodi.string(30120))
        path = li.getPath()
        info = self._play_details(video_id, resp, from_tv=player_url is not None)
        facts = playing_fact_properties(info, self.descriptions.get(video_id))
        set_properties(li, facts)
        self._apply_details(li, info)
        if not live:
            sponsorblock.apply(li, video_id)
        if self.params.get('t'):  # start part way in (a chapter, or a start time in the path)
            li.setProperty('StartOffset', self.params['t'])
            playback.request(video_id, self.params['t'])
        elif not live and self._resume_handed_over():
            playback.request_resume(self.url)
        elif live or self.handed_over:
            # Not resumed, whatever asked for it: the handed over playlist this live video starts, or an
            # earlier play of this path that never started.
            playback.forget()
        incognito = self._incognito()  # leaves the account's watch history and Watch later as they are
        report = kodi.setting_bool('report_history') and not incognito
        watch_later = False if incognito else watchlater.how(bool(self.params.get('wl')))
        if self.api.signed_in() and (report or rating.enabled() or watch_later):
            history.publish(video_id, path, report=report, watch_later=watch_later)
        overlay.expect(video_id, path, live, None if live else seekpreview.board(resp), facts)
        xbmcplugin.setResolvedUrl(self.handle, True, li)

    def overlay(self):
        """The player overlay (see overlay.py) on its Comments, Related videos or (for a live stream playing now)
        Live chat tab, for ?v= or else the add-on's video playing now. A related video picked in it plays full
        screen."""
        video_id = self.params.get('v') or overlay.playing_video()
        if not video_id:
            return self._notify(kodi.string(30345))
        loaders = {overlay.COMMENTS: lambda token: self._overlay_comments(video_id, token),
                   overlay.NEWEST_COMMENTS: lambda token: self._overlay_comments(video_id, token, comments.NEWEST),
                   overlay.RELATED: lambda token: self._overlay_related(video_id, token),
                   overlay.REPLIES: self._overlay_replies}
        if video_id == overlay.playing_video() and overlay.playing_live():
            loaders[overlay.CHAT] = lambda token: self._overlay_chat(video_id, token)
        tab = self.route.split('/')[-1]
        chosen = overlay.show(loaders, tab if tab in loaders else overlay.COMMENTS)
        if chosen:
            playback.request_fullscreen(chosen)
            xbmc.executebuiltin('PlayMedia(%s)' % url_for('play', v=chosen))
        return None

    def _overlay_comments(self, video_id, token=None, order=comments.TOP):
        """A page of the video's comments in `order` (top or newest first, else top when YouTube offers only that),
        as the overlay lists them, and the token for the next; the first page without `token`. ([], None) when
        they're off."""
        if not token:
            tokens = comments.order_tokens(self.fetch({'ep': 'next', 'v': video_id}))
            token = tokens.get(order) or tokens.get(comments.TOP)
        if not token:
            return [], None
        found, next_token = comments.parse_page(self.fetch({'ep': 'next', 'ctoken': token}))
        return [overlay_comment_item(comment) for comment in found], next_token

    def _overlay_chat(self, video_id, token=None):
        """A live stream's chat messages since `token` (the first ones without it), as the overlay lists them, the
        token for the next read and the seconds to wait for it. Where it has no chat, YouTube's reason as one notice
        and no token."""
        if not token:
            page = self.api.live_chat_page(video_id)
            token = livechat.first_token(page)
            if not token:
                return [overlay_notice_item(livechat.unavailable_message(page) or kodi.string(30374))], None, 0
        messages, next_token, wait = livechat.parse(self.api.live_chat(token))
        return [overlay_chat_item(message) for message in messages], next_token, wait

    def _overlay_replies(self, token):
        """A page of a comment's replies (the first starts with the comment itself), and the token for the next."""
        found, next_token = comments.parse_page(self.fetch({'ep': 'next', 'ctoken': token}))
        return [overlay_comment_item(comment, opens_replies=False) for comment in found], next_token

    def _overlay_related(self, video_id, token=None):
        """A page of the video's related videos, as the overlay lists them, and the token for the next."""
        desc = {'ep': 'next', 'ctoken': token} if token else {'ep': 'next', 'v': video_id}
        found, next_token = _related_batch(parser.parse_page(self.fetch(desc)))
        return [overlay_video_item(item) for item in found if item['kind'] == 'video'], next_token

    def _resolve_for_external_player(self, video_id):
        """Kodi's default player is an external one: give it the video's YouTube address to play itself.
        Content lookup would make Kodi fetch the page first to find out what it is."""
        li = xbmcgui.ListItem(path=external.watch_url(video_id), offscreen=True)
        li.setContentLookup(False)
        li.setMimeType('video/mp4')
        xbmcplugin.setResolvedUrl(self.handle, True, li)

    def _adaptive_item(self, video_id, resp, client, live):
        """The ListItem inputstream.adaptive plays: the sound only, a chosen quality or every quality. False when
        the viewer cancels the choice of quality, None with nothing to play."""
        ua = client['ua']
        if self._wants_audio_only(live):
            path, mime = self._audio_source(video_id, resp, ua, live)
        elif self.params.get('choose'):
            path, mime = self._chosen_source(video_id, resp, ua, live)
            if path is False:
                return False
        else:
            path, live_ua = self._live_dash(video_id, resp, client) if live else (None, None)
            if path:
                mime, ua = DASH_MIME, live_ua
            else:
                path, mime = self._stream_source(video_id, resp, ua, live)
        return self._isa_item(path, mime, ua, live) if path else None

    def _hls_item(self, video_id, resp):
        """The ListItem inputstream.adaptive plays for a video with no DASH manifest to play (the service isn't running
        to serve one, or no format is fit for one) when its response has no HLS either: the HLS of HLS_CLIENT's.
        None when the response had HLS, which was tried, or that client gives none."""
        if resp.get('streamingData', {}).get('hlsManifestUrl'):
            return None
        try:
            other, client = self.api.player_as(video_id, HLS_CLIENT)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('%s: no %s stream (%s)' % (video_id, HLS_CLIENT, exc))
            return None
        address = (other or {}).get('streamingData', {}).get('hlsManifestUrl')
        if not address:
            return None
        kodi.log('%s: no DASH manifest, playing the %s HLS' % (video_id, HLS_CLIENT))
        return self._isa_item(_relayed(address, video_id), HLS_MIME, client['ua'], False)

    def _isa_item(self, path, mime, ua, live):
        """The ListItem inputstream.adaptive plays `path` with, within the Maximum quality setting and picking its
        quality as the Stream selection setting says, unless the viewer chose the quality."""
        li = _stream_item(path, mime, ua, from_start=live and bool(self.params.get('from_start')))
        if not self.params.get('choose'):
            _cap_resolution(li)
            # ISA's adaptive start picks a live stream's quality by a guess at the bandwidth and, on Kodi 21, stays
            # there: 480p30 of a 1080p60 stream. Fixed resolution plays the best within the cap.
            selection = 'fixed-res' if live else stream_selection_type(kodi.setting_int(STREAM_SELECTION))
            if selection:
                li.setProperty(ISA + '.stream_selection_type', selection)
        return li

    def _wants_sabr(self, live):
        """Whether to play through inputstream.sabr what the app clients offer: a video with the experimental
        SABR playback setting on, a live stream when the Live streams setting picks inputstream.sabr (see sabr.py),
        where it can (see _can_play_sabr)."""
        wanted = kodi.setting_int(livedash.SETTING) == livedash.SABR if live else kodi.setting_bool(sabr.SETTING)
        return wanted and self._can_play_sabr(live)

    def _can_play_sabr(self, live):
        """Whether inputstream.sabr can play this: a video or live stream played with its picture at every
        quality, with inputstream.sabr installed and the service running to answer its reloads. A live stream's
        Play from start isn't one: inputstream.sabr starts at the live edge."""
        if self.params.get('choose') or self._wants_audio_only(live) or (live and self.params.get('from_start')):
            return False
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        return bool(port) and sabr.installed()

    def _tv_fallback(self, video_id):
        """When the app clients refused the video: the signed-in TV player's response and its player script's
        address (see InnerTube.player_tv). The TV player takes the sign-in, so it plays what the account may watch
        (members-only and age-restricted videos), but only over SABR, from an address whose n inputstream.sabr
        solves. So it's asked only while signed in, for a video inputstream.sabr can play (whatever the SABR
        playback setting: this plays only what would otherwise not play at all), from a version that solves n.
        (None, None) otherwise, or when the TV player has no SABR address for it either."""
        if not (self.api.signed_in() and self._can_play_sabr(False) and sabr.solves_n()):
            return None, None
        try:
            resp, player_url = self.api.player_tv(video_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('the TV player refused %s too: %s' % (video_id, exc))
            return None, None
        status = resp.get('playabilityStatus', {})
        if status.get('status') != 'OK' or _is_live(resp) or not player_url or not sabr.streaming(resp)[0]:
            kodi.log('the TV player gave %s for %s' % (status.get('status'), video_id))
            return None, None
        kodi.log('playing %s from the signed-in TV player' % video_id)
        return resp, player_url

    def _sabr_item(self, video_id, resp, client, player_url=None):
        """The ListItem inputstream.sabr plays, with the formats the playback settings allow and the caption
        tracks as subtitle files; None when the response has no SABR address or nothing usable. `player_url`
        names the player script whose n inputstream.sabr solves, for an address that carries n."""
        formats = resp.get('streamingData', {}).get('adaptiveFormats', [])
        offer = sabr.hdr_videos if player_url is None and sabr.has_hdr(formats) else sabr.videos
        videos = offer(formats, kodi.setting_int('max_quality'), kodi.setting('codec') or 'any',
                       kodi.setting_bool('allow_hdr'), _video_codecs())
        audios = sabr.audios(formats, _audio_codecs(), kodi.setting_bool('audio_surround'))
        if not videos or not audios:
            kodi.log('no formats for %s over SABR as the settings are, playing it with inputstream.adaptive' % video_id)
            return None
        audio = sabr.start_audio(audios, kodi.setting('audio_track') or 'original', self.api.hl,
                                 kodi.setting('audio_codec') or 'any')
        if _is_live(resp):
            videos = [sabr.best_video(videos)]  # one quality, the best allowed (see sabr.py)
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        li = sabr.list_item(resp, client, videos, audios, sabr.start_video(videos), audio,
                            sabr.reload_address(port, video_id, client['key']), player_url)
        if li is None:
            kodi.log('no SABR address for %s, playing it with inputstream.adaptive' % video_id)
            return None
        kodi.log('playing %s through inputstream.sabr (%s, %d video and %d audio formats)'
                 % (video_id, client['key'], len(videos), len(audios)))
        li.setSubtitles(self._sabr_subtitles(video_id, resp, client['ua'], port))
        return li

    def _sabr_subtitles(self, video_id, resp, ua, port):
        """The caption tracks as WebVTT files from the service (Kodi reads no TTML file), each named with its
        language so Kodi shows it."""
        subs = _subtitles(resp, self.api.hl, fmt='vtt')
        languages = [sub['lang'] for sub in subs]
        _proxy_subtitles(video_id, subs, ua, port)
        return ['http://127.0.0.1:%s/sub/%s/%d.%s.vtt' % (port, video_id, index, lang)
                for index, lang in enumerate(languages)]

    def _wants_audio_only(self, live):
        """Whether to play the sound only: when asked to (by a menu, or audio=1 in the URL), or by the Audio
        only setting unless this play asked for the picture or for a quality. Live streams always play with
        their picture."""
        if live:
            return False
        if self.mode:
            return self.mode == 'audio'
        if self.params.get('audio'):
            return True
        return audio_only() and not self.params.get('video') and not self.params.get('choose')

    def _fail_resolve(self, message):
        self._notify(message, error=True)
        xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem(offscreen=True))

    def _sabr_response(self, video_id, resp, client, live):
        """The player response inputstream.sabr plays from: the Android client's when it has a SABR address for
        the same kind of stream (see SABR_CLIENT), else the one in hand."""
        if client.get('key') == SABR_CLIENT:
            return resp, client
        try:
            other, other_client = self.api.player_as(video_id, SABR_CLIENT)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('%s: no %s stream (%s)' % (video_id, SABR_CLIENT, exc))
            return resp, client
        if other and _is_live(other) == live and sabr.streaming(other)[0]:
            kodi.log('%s: SABR from the %s client, not %s' % (video_id, SABR_CLIENT, client['key']))
            return other, other_client
        return resp, client

    def _muxed_live(self, video_id, resp, client):
        """A live stream from the Android client when the one in hand keeps its sound apart (see _demuxed_hls):
        inputstream.adaptive on Kodi 21 can't line packed audio up with the video, so the stream plays without
        sound. The Android client's variants carry their sound in the same MPEG-TS segments. What's in hand
        when that client has no such stream."""
        if not _demuxed_hls(resp) or client.get('key') == MUXED_LIVE_CLIENT:
            return resp, client
        try:
            other, other_client = self.api.player_as(video_id, MUXED_LIVE_CLIENT)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('live %s: no %s stream (%s)' % (video_id, MUXED_LIVE_CLIENT, exc))
            return resp, client
        if other and _is_live(other) and other.get('streamingData', {}).get('hlsManifestUrl') \
                and not _demuxed_hls(other):
            kodi.log('live %s: playing the %s stream, its sound in the video segments' % (video_id, MUXED_LIVE_CLIENT))
            return other, other_client
        return resp, client

    def _live_dash(self, video_id, resp, client):
        """(path, user agent) of a live stream's DASH manifest from the service, with the last hours to rewind,
        when the Live streams setting asks for it (see livedash); (None, None) to play its HLS instead. It's built
        from the Android client's formats, asked for when the response in hand is another client's."""
        if not livedash.wanted():
            return None, None
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        if not port or relay.enabled():  # the relay rewrites no SegmentTemplate address
            kodi.log('live DASH: %s, playing HLS' % ('no service' if not port else 'through the relay'))
            return None, None
        if client.get('key') != livedash.CLIENT:
            resp, client = self._live_client(video_id)
        path = livedash.prepare(video_id, resp, client['ua'], port) if resp else None
        return (path, client['ua']) if path else (None, None)

    def _live_client(self, video_id):
        """(player response, client) of a live stream from the client livedash builds from; (None, None) if it
        has none."""
        try:
            resp, client = self.api.player_as(video_id, livedash.CLIENT)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('live DASH: no %s stream for %s (%s)' % (livedash.CLIENT, video_id, exc))
            return None, None
        return (resp, client) if resp and _is_live(resp) else (None, None)

    def _stream_source(self, video_id, resp, ua, live):
        """(path, mime) to play: the local DASH manifest, else YouTube's HLS manifest, else (None, None)."""
        if not live:
            path = self._serve_manifest(video_id, resp, ua)
            if path:
                return path, DASH_MIME
        hls = resp.get('streamingData', {}).get('hlsManifestUrl')
        if hls:
            return _relayed(hls, video_id), HLS_MIME
        return None, None

    def _audio_source(self, video_id, resp, ua, live):
        """(path, mime) of a manifest with only the audio, else what _stream_source would play."""
        manifest = mpd.build_audio(resp, audio_pref=kodi.setting('audio_track') or 'original', ui_lang=self.api.hl,
                                   audio_codecs=_audio_codecs(), audio_codec=kodi.setting('audio_codec') or 'any',
                                   surround=kodi.setting_bool('audio_surround'),
                                   remove_similar=kodi.setting_bool('remove_similar_streams'),
                                   single_audio=kodi.setting_bool(SINGLE_AUDIO))
        path = self._write_manifest(video_id, manifest) if manifest else None
        if path:
            return path, DASH_MIME
        return self._stream_source(video_id, resp, ua, live)

    def _chosen_source(self, video_id, resp, ua, live):
        """Like _stream_source, at a quality the viewer picks: a DASH manifest of only that quality, or a live
        stream's HLS playlist cut down to that variant. (False, None) when they cancel. With nothing to
        choose from, it plays as _stream_source would."""
        if live:
            url = resp.get('streamingData', {}).get('hlsManifestUrl')
            playlist = self._hls_playlist(url, ua)
            options = hls.variants(playlist, url) if playlist else []
            if options:
                index = _select_quality([quality_label(height, fps, bitrate=rate) for height, fps, _, rate in options])
                if index < 0:
                    return False, None
                path = self._serve_hls(video_id, hls.keep_variant(playlist, url, options[index][2]), url)
                if path:
                    return path, HLS_MIME
        else:
            formats = resp.get('streamingData', {}).get('adaptiveFormats', [])
            video_codecs = _video_codecs()
            options = mpd.qualities(formats, kodi.setting('codec') or 'any', kodi.setting_bool('allow_hdr'),
                                    video_codecs=video_codecs)
            if options:
                index = _select_quality([quality_label(*option,
                                                       bitrate=mpd.bitrate_of(formats, option,
                                                                              video_codecs=video_codecs))
                                         for option in options])
                if index < 0:
                    return False, None
                path = self._serve_manifest(video_id, resp, ua, quality=options[index])
                if path:
                    return path, DASH_MIME
        return self._stream_source(video_id, resp, ua, live)

    @staticmethod
    def _hls_playlist(url, ua):
        """A live stream's HLS master playlist, '' when it can't be read."""
        if not url:
            return ''
        try:
            _, body = http.request(url, headers={'User-Agent': ua})
        except http.HTTPError as exc:
            kodi.log('no HLS playlist: %s' % exc)
            return ''
        return body.decode('utf-8', 'replace')

    @staticmethod
    def _serve_hls(video_id, playlist, base_url):
        """Write an HLS master playlist for the local server and return its URL, or None without the server.
        `base_url` is where the playlist came from, for its relative addresses."""
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        if not port:
            kodi.log('manifest server not running, playing every quality')
            return None
        if relay.enabled():
            playlist = relay.rewrite_playlist(playlist, base_url, port)
        with open(kodi.temp_file('%s.m3u8' % video_id), 'w', encoding='utf-8') as handle:
            handle.write(playlist)
        return 'http://127.0.0.1:%s/hls/%s.m3u8' % (port, video_id)

    def _serve_manifest(self, video_id, resp, ua, quality=None):
        """Write the DASH manifest for the local server and return its URL, or None. `quality` (an
        mpd.quality_of() tuple) limits it to that quality; otherwise it holds every quality and codec, and
        the Maximum quality setting goes to ISA (see _cap_resolution)."""
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        subs = _subtitles(resp, self.api.hl)
        if subs and port:
            _proxy_subtitles(video_id, subs, ua, port)
        elif port:
            subs = _blank_subtitles(video_id, ua, port)
        single_video = kodi.setting_bool(SINGLE_VIDEO)
        manifest = mpd.build(resp, max_height=0 if quality else manifest_height(kodi.setting_int('max_quality'),
                                                                               single_video),
                             codec=kodi.setting('codec') or 'any', allow_hdr=kodi.setting_bool('allow_hdr'),
                             audio_pref=kodi.setting('audio_track') or 'original', ui_lang=self.api.hl,
                             subtitles=subs, quality=quality, rate=_rate_kind(resp, ua) if port else None,
                             audio_codecs=_audio_codecs(), audio_codec=kodi.setting('audio_codec') or 'any',
                             surround=kodi.setting_bool('audio_surround'),
                             remove_similar=kodi.setting_bool('remove_similar_streams'),
                             single_video=single_video, single_audio=kodi.setting_bool(SINGLE_AUDIO),
                             video_codecs=_video_codecs())
        if not manifest:
            return None
        return self._write_manifest(video_id, manifest)

    @staticmethod
    def _write_manifest(video_id, manifest):
        """Write a DASH manifest for the local server and return its URL, or None without the server."""
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        if not port:
            kodi.log('manifest server not running, falling back to HLS')
            return None
        if relay.enabled():
            manifest = relay.rewrite_mpd(manifest, port)
        with open(kodi.temp_file('%s.mpd' % video_id), 'w', encoding='utf-8') as handle:
            handle.write(manifest)
        return 'http://127.0.0.1:%s/mpd/%s.mpd' % (port, video_id)

    def play_playlist(self):
        """Play a playlist (or a mix) as Kodi's video playlist, in the order asked for, from the video
        asked for."""
        playlist_id = self.params['list']
        if self.handle >= 0:
            # Started as a playable item (the Play button in a page header's info dialog): let Kodi's own
            # attempt fail now, before the playlist starts, or Kodi counts the failure against the
            # playlist and skips its first video.
            xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem(offscreen=True))
        items = self._playlist_videos(playlist_id)
        if not items:
            self._notify(kodi.string(30124))
            return
        self._end(False)
        videos = [(video_id_of(item), item['title'], item['thumb']) for item in items]
        start = self.params.get('v')
        _order_videos(videos, self.params.get('order'), start)
        position = next((i for i, video in enumerate(videos) if video[0] == start), 0)
        # A video handed over with its playlist resumes like one handed over alone (see _resume_handed_over).
        resume = videos[position][0] == start and self._resume_handed_over()
        self._play_videos(videos, position, watch_later=playlist_id == WATCH_LATER, incognito=self._incognito(),
                          resume=resume)

    def _incognito(self):
        """Whether this play asked to stay out of the account's watch history (incognito=true or 1, as browser
        extensions send from a private window): nothing is reported to it, nothing taken off Watch later."""
        return self.params.get('incognito', '').lower() in ('1', 'true')

    def _playlist_videos(self, playlist_id):
        """A playlist's video tiles. Mixes (RD...) have no playlist page; they come from the watch page."""
        if is_mix(playlist_id):
            return self._mix_items(playlist_id)[0]
        page = parser.parse_page(self.fetch({'ep': 'browse', 'id': 'VL' + playlist_id}))
        return [i for s in page['shelves'] for i in s['items'] if i['kind'] == 'video']

    def shorts(self):
        """Like the TV app's Shorts button: start playing the Shorts feed as a playlist."""
        self._end(False)
        videos = self.api.shorts(self.params.get('params'))
        if not videos:
            self._notify(kodi.string(30124))
            return
        self._play_videos((video_id, video_id, thumb) for video_id, thumb in videos)

    @staticmethod
    def _play_videos(videos, position=0, watch_later=False, incognito=False, resume=False):
        """Play (video_id, title, thumb) entries as Kodi's video playlist, from the one at `position`
        (watch_later: they are Watch later's, so watched ones can be taken off it; incognito: each plays as
        incognito, see _incognito; resume: that one from Kodi's resume point for it)."""
        def path(video_id):
            return url_for('play', v=video_id, wl=1 if watch_later else None, incognito=1 if incognito else None)
        videos = list(videos)
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        for video_id, title, thumb in videos:
            li = xbmcgui.ListItem(title, offscreen=True)
            relay.set_art(li, {'thumb': thumb, 'icon': thumb})
            li.getVideoInfoTag().setTitle(title)
            li.setProperty('IsPlayable', 'true')
            playlist.add(path(video_id), li)
        if 0 <= position < len(videos):
            playback.request_fullscreen(videos[position][0])
            if resume:
                playback.request_resume(path(videos[position][0]))
        xbmc.Player().play(playlist, startpos=position)

    def _play_details(self, video_id, resp, from_tv=False):
        """parser.video_details for the video being played. The signed-in TV player's response (see _tv_fallback)
        names no title, author or description, which left the player naming the video "play" from its URL, so
        for that one they come from the next response, as the watch page shows them."""
        info = parser.video_details(resp)
        if info['title'] or not from_tv:
            return info
        try:
            return parser.video_details(resp, self.api.next(video_id))
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('no title for %s: %s' % (video_id, exc))
            return info

    def _resume_handed_over(self):
        """Whether to resume what a path of earlier versions or a YouTube link (see compat) plays, as a remote
        (Kore, Yatse) hands a video over with Player.Open. Kodi keeps a resume point for such a path too, but
        only offers it for what the viewer picks in one of its lists, and otherwise starts at 0:00. Not when
        Kodi resumes already, nor when the viewer picked that path in a list (another add-on's, a widget):
        then Kodi offered to resume, and the viewer chose to play from the beginning."""
        return (self.handed_over and not self.kodi_resumes and kodi.setting_bool('resume_handed_over')
                and xbmc.getInfoLabel('ListItem.FileNameAndPath') != self.url)

    def _apply_details(self, li, info):
        # Keep the description, so the video's plot in listings has it from now on.
        self.descriptions.remember_details(info)
        _set_details_tag(li.getVideoInfoTag(), info)
        # The label too: played by its URL (a remote, JSON-RPC Player.Open), Kodi would otherwise name the
        # item after the URL's last part, "play".
        li.setLabel(info['title'])
        thumb = 'https://i.ytimg.com/vi/%s/maxresdefault.jpg' % info['video_id'] if info['video_id'] else info['thumb']
        self._set_art(li, {'thumb': info['thumb'] or thumb, 'icon': info['thumb'] or thumb,
                   'fanart': self._channel_fanart(info.get('channel_id')) or thumb})

    def _signed_in(self):
        """Whether an account is signed in, read once per listing (it decides each video's Rate item)."""
        if self.signed_in is None:
            self.signed_in = self.api.signed_in()
        return self.signed_in

    def _subscribed(self):
        """The account's channel ids, read once per listing; None when signed out (no Subscribe items)."""
        if self.subscriptions is None and self._signed_in():
            try:
                self.subscriptions = self.subscribed()
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('no subscriptions for the menus: %s' % exc)
                self.subscriptions = set()
        return self.subscriptions

    def _hidden_menu(self):
        """The video menu entries to leave out, read once per listing."""
        if self.hidden_menu is None:
            self.hidden_menu = hidden_menu_entries()
        return self.hidden_menu

    def _local(self):
        """The local subscriptions' channel ids, read once per listing."""
        if self.local_ids is None:
            self.local_ids = localsubs.ids()
        return self.local_ids

    def _favourite_keys(self):
        """The favourites' (kind, id), read once per listing."""
        if self.favourite_keys is None:
            self.favourite_keys = favourites.kept_keys()
        return self.favourite_keys

    def favourites_list(self):
        """The favourites: channels, then playlists, then videos, each newest first."""
        found = [favourites.as_item(entry) for entry in favourites.by_kind(favourites.entries())]
        rendered = self._render_items(found, browse_id=icons.FAVOURITES)
        if not found:
            self._notify(kodi.string(30379))
        self._finish_listing(rendered or [{'kind': 'folder'}])

    def favourites_add(self):
        p = self.params
        if favourites.add({'kind': p['kind'], 'id': p['id'], 'title': p.get('title') or p['id'],
                           'thumb': p.get('thumb'), 'channel': p.get('channel'), 'channel_id': p.get('cid')}):
            self._notify(kodi.formatted(30380, p.get('title') or p['id']))
        xbmc.executebuiltin('Container.Refresh')

    def favourites_remove(self):
        if favourites.remove(self.params['kind'], self.params['id']):
            xbmc.executebuiltin('Container.Refresh')

    def local_subscriptions(self):
        """Import and New feed... at the top, then New uploads (the feed) once there are channels, then the local feeds,
        then a folder per channel followed here, by name."""
        self._add_import_item()
        self._add_new_feed_item()
        followed = localsubs.channels()
        if followed:
            self._add_local_feed_item()
        for feed in localfeeds.feeds():
            self._add_feed_folder(feed)
        for channel in followed:
            self._add_folder_item(parser.channel_item(channel['id'], channel['title'],
                                                      self.banners.avatar_address(channel['id'])))
        self._finish_listing([{'kind': 'folder'}])

    def _add_local_feed_item(self):
        li = xbmcgui.ListItem('[B]%s[/B]' % kodi.string(30204), offscreen=True)
        li.getVideoInfoTag().setPlot(kodi.string(30384))
        relay.set_art(li, {'icon': icons.media('new_uploads.png'), 'thumb': icons.media('new_uploads.png')})
        li.setProperty('SpecialSort', 'top')
        self._add(url_for('local/feed'), li, True)

    def _add_new_feed_item(self):
        li = xbmcgui.ListItem('[B]%s[/B]' % kodi.string(30421), offscreen=True)
        li.getVideoInfoTag().setPlot(kodi.string(30424))
        relay.set_art(li, {'icon': icons.media('new_uploads.png'), 'thumb': icons.media('new_uploads.png')})
        li.setProperty('SpecialSort', 'top')
        # Not a folder: it only opens a dialog (see search/new).
        self._add(url_for('local/feeds/new'), li, False)

    def _add_feed_folder(self, feed):
        li = xbmcgui.ListItem(feed['name'], offscreen=True)
        li.getVideoInfoTag().setPlot(feed_plot(feed))
        relay.set_art(li, {'icon': icons.media('new_uploads.png'), 'thumb': icons.media('new_uploads.png')})
        li.setProperty('SpecialSort', 'top')
        menu = [(kodi.string(30428), 'RunPlugin(%s)' % url_for('local/feeds/rename', id=feed['id'])),
                (kodi.string(30429), 'RunPlugin(%s)' % url_for('local/feeds/delete', id=feed['id'])),
                (kodi.string(30106), 'RunPlugin(%s)' % url_for('pin', id=icons.LOCAL_FEED + feed['id'],
                                                               feed=feed['id'], title=feed['name']))]
        self._add(url_for('local/feeds/show', id=feed['id']), li, True, menu)

    def local_feed(self):
        """The local subscriptions' newest uploads (see _list_feed)."""
        self._list_feed(allsubs.local_ids(), 'local/feed')

    def local_feeds_show(self):
        """A local feed's channels' newest uploads (see _list_feed); how to add channels while it has none."""
        feed_id = self.params['id']
        channel_ids = localfeeds.channel_ids(feed_id)
        if not channel_ids:
            self._notify(kodi.string(30427))
            self._finish_listing([{'kind': 'folder'}])
            return
        self._list_feed(channel_ids, 'local/feeds/show', id=feed_id)

    def local_feeds_channel(self):
        if choose_feeds(self.params['id'], self.params.get('name') or ''):
            self._notify(kodi.string(30426))
            xbmc.executebuiltin('Container.Refresh')

    def local_feeds_new(self):
        if new_feed():
            xbmc.executebuiltin('Container.Refresh')

    def local_feeds_rename(self):
        if rename_feed(self.params['id']):
            xbmc.executebuiltin('Container.Refresh')

    def local_feeds_delete(self):
        if delete_feed(self.params['id']):
            xbmc.executebuiltin('Container.Refresh')

    def all_subscriptions(self):
        """The account's and the local subscriptions' newest uploads as one feed (see allsubs, _list_feed)."""
        self._list_feed(allsubs.channel_ids(self), 'subscriptions/all')

    def _list_feed(self, channel_ids, route, **route_params):
        """The channels' newest uploads, newest first, as the service has read them (see localfeed),
        LOCAL_FEED_PAGE at a time, the next page at `route` with `route_params`. A short list's channels never read
        are read now; while channels are left to read, it says how many have been."""
        channels = localfeed.read_unread(channel_ids)
        videos = localfeed.newest(channel_ids, channels)
        offset = self._feed_offset()
        shown = videos[offset:offset + LOCAL_FEED_PAGE]
        remember_feed(self.descriptions, shown)
        items = [feed_item(video) for video in shown]
        rendered = self._render_items(items)
        if offset + LOCAL_FEED_PAGE < len(videos):
            self._add_next_url(url_for(route, offset=offset + LOCAL_FEED_PAGE, n=self._page_number() + 1,
                                      **route_params))
        read = sum(1 for channel_id in channel_ids if channel_id in channels)
        if read < len(channel_ids):
            self._notify(kodi.formatted(30386, read, len(channel_ids)))
        elif not items:
            self._notify(kodi.string(30385))
        self._finish_listing(rendered or [{'kind': 'folder'}])

    def _feed_offset(self):
        try:
            return max(0, int(self.params.get('offset') or 0))
        except ValueError:
            return 0

    def _add_import_item(self):
        li = xbmcgui.ListItem('[B]%s[/B]' % kodi.string(30284), offscreen=True)
        li.getVideoInfoTag().setPlot(kodi.string(30285))
        relay.set_art(li, {'icon': icons.media('channels.png'), 'thumb': icons.media('channels.png')})
        li.setProperty('SpecialSort', 'top')
        # Not a folder: it only opens dialogs (see search/new).
        self._add(url_for('local/import'), li, False)

    def local_import(self):
        if import_local_subscriptions():
            xbmc.executebuiltin('Container.Refresh')

    def import_v7(self):
        """Settings > Maintenance > Import version 7's bookmarks."""
        import_v7_bookmarks()

    def local_add(self):
        add_local_subscription(self.params['id'], self.params.get('name') or '')
        xbmc.executebuiltin('Container.Refresh')

    def local_remove(self):
        if remove_local_subscription(self.params['id'], self.params.get('name') or ''):
            xbmc.executebuiltin('Container.Refresh')

    def subscribe(self):
        """Subscribe to a channel, or unsubscribe with remove=1 after asking."""
        channel_id, name, remove = self.params['id'], self.params.get('name') or '', bool(self.params.get('remove'))
        if remove and not xbmcgui.Dialog().yesno(kodi.ADDON.getAddonInfo('name'), kodi.formatted(30271, name)):
            return
        try:
            if remove:
                self.api.unsubscribe(channel_id)
            else:
                self.api.subscribe(channel_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log_error('could not change the subscription to %s: %s' % (channel_id, exc))
            self._notify(kodi.string(30270), error=True)
            return
        self._notify(kodi.formatted(30269 if remove else 30268, name))
        kodi.Cache.prune(0)  # the cached subscriptions (for the menus) and Subscriptions page are out of date
        xbmc.executebuiltin('Container.Refresh')

    def rate(self):
        """Rate in a video's context menu; with status=LIKE or DISLIKE, a player's one-press button."""
        status = self.params.get('status', '').upper()
        if status in ('LIKE', 'DISLIKE'):
            rating.toggle(self.params['v'], status, self.api)
        else:
            rating.from_menu(self.params['v'], self.api)

    def refresh(self):
        """Load the listing again from YouTube: pages are cached for a while, so drop the cache first."""
        kodi.Cache.prune(0)
        xbmc.executebuiltin('Container.Refresh')

    def watch_later(self):
        """Save a video to Watch later, or take it off with remove=1 (and show Watch later without it)."""
        video_id, remove = self.params['v'], bool(self.params.get('remove'))
        try:
            if remove:
                self.api.remove_from_playlist(WATCH_LATER, video_id)
            else:
                self.api.add_to_playlist(WATCH_LATER, video_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log_error('could not change Watch later for %s: %s' % (video_id, exc))
            self._notify(kodi.string(30263), error=True)
            return
        self._notify(kodi.string(30262 if remove else 30261))
        kodi.Cache.prune(0)  # a cached Watch later page would still show it as it was
        if remove:
            xbmc.executebuiltin('Container.Refresh')

    def playlist_save(self):
        """Save to playlist: tick the account's playlists that should hold the video, then add it to or take
        it off each one whose tick changed."""
        video_id = self.params['v']
        playlists = self.own_playlists(video_id)
        if not playlists:
            self._notify(kodi.string(30279))
            return
        chosen = choose_playlists(playlists)
        if chosen is None:
            return
        adds, removes = playlist_changes(playlists, chosen)
        if not adds and not removes:
            return
        try:
            self.edit_playlists(video_id, adds, removes)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log_error('could not change the playlists for %s: %s' % (video_id, exc))
            self._notify(kodi.string(30282), error=True)
            return
        self._notify(kodi.string(30280))
        kodi.Cache.prune(0)  # cached playlist pages would still list it as they were
        if removes:
            xbmc.executebuiltin('Container.Refresh')

    def own_playlists(self, video_id):
        """The account's playlists apart from Watch later (it has its own menu entry), each saying whether
        it holds the video."""
        options = parser.add_to_playlist_options(self.api.playlist_options(video_id))
        return [p for p in options if p['id'] != WATCH_LATER]

    def edit_playlists(self, video_id, adds, removes):
        """Add the video to the playlists in `adds` and take it off those in `removes`."""
        for playlist_id in adds:
            self.api.add_to_playlist(playlist_id, video_id)
        for playlist_id in removes:
            self.api.remove_from_playlist(playlist_id, video_id)

    def playlist_unsave(self):
        """Remove from library: take a playlist saved from another channel out of the account's library."""
        self.api.remove_saved_playlist(self.params['list'])
        self._notify(kodi.string(30335))
        kodi.Cache.prune(0)  # cached pages would still list it
        xbmc.executebuiltin('Container.Refresh')

    def playlist_remove(self):
        """Remove from playlist: take the listed entry off the account's playlist, then show it without."""
        playlist_id, set_video_id = self.params.get('list'), self.params['sv']
        try:
            self.api.remove_playlist_entry(playlist_id, set_video_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log_error('could not remove %s from %s: %s' % (set_video_id, playlist_id, exc))
            self._notify(kodi.string(30282), error=True)
            return
        self._notify(kodi.string(30281))
        kodi.Cache.prune(0)  # a cached page of the playlist would still list it
        xbmc.executebuiltin('Container.Refresh')

    def chapters(self):
        """Pick a chapter: seek to it when this video is playing, otherwise start the video there."""
        video_id = self.params['v']
        found = parser.chapters(self.fetch({'ep': 'next', 'v': video_id}))
        if not found:
            self._notify(kodi.string(30140))
            return
        items = []
        for chapter in found:
            li = xbmcgui.ListItem(chapter['title'], format_time(chapter['start']), offscreen=True)
            relay.set_art(li, {'thumb': chapter['thumb'], 'icon': chapter['thumb']})
            items.append(li)
        player = xbmc.Player()
        # isPlaying, not isPlayingVideo: a video played as audio only is still this video.
        playing = player.isPlaying() and video_id in player.getPlayingFile()
        current = player.getTime() if playing else -1
        preselect = max([i for i, c in enumerate(found) if c['start'] <= current] or [0])
        choice = xbmcgui.Dialog().select(kodi.string(30139), items, preselect=preselect,
                                         useDetails=True)
        if choice < 0:
            return
        start = found[choice]['start']
        if playing:
            player.seekTime(start)
        else:
            li = xbmcgui.ListItem(found[choice]['title'], offscreen=True)
            li.setProperty('IsPlayable', 'true')
            li.setProperty('StartOffset', '%.3f' % start)
            player.play(url_for('play', v=video_id, t='%.3f' % start), li)

    def comments(self):
        """A video's comments a page at a time, Top first or ?sort=newest. ?parent= lists a comment's
        replies (?ctoken=), starting with the comment itself."""
        token = self.params.get('ctoken') or self._comments_token()
        if not token:
            self._notify(kodi.string(30314))
            return self._end(False)
        found, next_token = comments.parse_page(self.fetch({'ep': 'next', 'ctoken': token}))
        if not self.params.get('ctoken'):
            self._add_order_switch()
        for comment in found:
            self._add_comment(comment)
        if next_token:
            self._add_next_url(url_for('comments', v=self.params['v'], ctoken=next_token,
                                       parent=self.params.get('parent'), n=self._page_number() + 1))
        xbmcplugin.setContent(self.handle, 'files')
        xbmcplugin.addSortMethod(self.handle, xbmcplugin.SORT_METHOD_UNSORTED, labelMask='%L',
                                 label2Mask=COMMENT_LABEL2)
        self._end()

    def _comments_token(self):
        """The token for the first page of the video's comments in the asked order, or None when they're off."""
        tokens = comments.order_tokens(self.fetch({'ep': 'next', 'v': self.params['v']}))
        return tokens.get(self.params.get('sort', comments.TOP)) or tokens.get(comments.TOP)

    def _add_order_switch(self):
        """The other order, at the top of the first page: Newest first on Top comments, and back."""
        newest = self.params.get('sort') == comments.NEWEST
        li = _own_folder_item(kodi.string(30312 if newest else 30313))
        relay.set_art(li, {'icon': 'DefaultFolder.png'})
        li.setProperty('SpecialSort', 'top')
        self._add(url_for('comments', v=self.params['v'], sort=None if newest else comments.NEWEST), li, True)

    def _add_comment(self, comment):
        """A comment: its text on one line, who wrote it and when beside it. One with replies opens them; any
        other, and the comment heading its replies, shows its full text (see read_comment)."""
        heading = comment['id'] == self.params.get('parent')
        li = xbmcgui.ListItem(' '.join(comment['text'].split()), comment_line(comment), offscreen=True)
        relay.set_art(li, {'thumb': comment['thumb'], 'icon': comment['thumb'] or 'DefaultUser.png'})
        li.setProperty('comment', comment['text'])
        li.setProperty('author', comment['author'])
        _set_comment_info(li, comment)
        if heading:
            li.setProperty('SpecialSort', 'top')
        opens_replies = bool(comment['replies_token']) and not heading
        if opens_replies:
            url = url_for('comments', v=self.params['v'], ctoken=comment['replies_token'], parent=comment['id'])
        else:
            url = url_for('comments/read', c=comment['id'])
        self._add(url, li, opens_replies)

    def read_comment(self):
        """The chosen comment's full text in Kodi's text viewer, headed by its author. Read from the list item,
        which is still the focused one when Kodi runs this."""
        self._end(False)
        text = xbmc.getInfoLabel('ListItem.Property(comment)')
        if text:
            xbmcgui.Dialog().textviewer(xbmc.getInfoLabel('ListItem.Property(author)'), text)

    def details(self):
        """The info dialog for a channel or playlist page's header. Videos use Kodi's own Information,
        whose list item already carries the watch page's details."""
        if self.params.get('header'):
            self._header_details(json.loads(self.params['header']))

    def _header_details(self, header):
        li = xbmcgui.ListItem(header['title'], offscreen=True)
        tag = li.getVideoInfoTag()
        tag.setTitle(header['title'])
        tag.setPlot(header['plot'])
        self._set_art(li, {k: v for k, v in (('thumb', header.get('thumb')), ('fanart', header.get('fanart'))) if v})
        # The info dialog always has a Play button; without a path it fails with "One or more items
        # failed to play". On a playlist or channel page it plays everything, like "Play all".
        if self.params.get('list'):
            li.setPath(url_for('play_playlist', list=self.params['list']))
        xbmcgui.Dialog().info(li)

    def tv_interface(self):
        from .tv import open_window

        if self.handle >= 0:
            # Opened as a folder: a home menu shortcut (ActivateWindow(Videos,...)) or a widget. Kodi gets no
            # listing, so it would show the Videos window behind the TV interface and again once it closes;
            # put Home in its place instead.
            self._end(False)
            xbmc.executebuiltin('ReplaceWindow(Home)')
        open_window()

    def pin(self):
        state = self._state()
        menu = state.setdefault('menu', {})
        pinned = [p for p in menu.get('pinned', []) if p['id'] != self.params['id']]
        pin = {'id': self.params['id'], 'title': self.params.get('title', ''), 'thumb': self.params.get('thumb', '')}
        if self.params.get('params'):
            # Library's Featured tiles share a browse id with other pages; their params pick the page
            # (Watch later is FEmy_youtube with params cAc=).
            pin['params'] = self.params['params']
        if self.params.get('browse'):
            # An entry with an id of its own that opens another page's list (Subscriptions' channels).
            pin['browse_id'] = self.params['browse']
        if self.params.get('tabs'):
            pin['tabs'] = 1
        if self.params.get('feed'):
            pin['feed'] = self.params['feed']  # a local feed (see localfeeds), named as it is now when listed
        if self.params.get('label', '').isdigit():
            pin['label'] = int(self.params['label'])  # the add-on's own string for its title (see pinned_title)
        pinned.append(pin)
        menu['pinned'] = pinned
        self._save_state(state)
        self._notify(kodi.string(30119))

    def unpin(self):
        state = self._state()
        menu = state.setdefault('menu', {})
        menu['pinned'] = [p for p in menu.get('pinned', []) if p['id'] != self.params['id']]
        menu['order'] = [x for x in menu.get('order', []) if x != self.params['id']]
        self._save_state(state)
        xbmc.executebuiltin('Container.Refresh')

    def customise_menu(self):
        dialog = xbmcgui.Dialog()
        changed = False
        while True:
            choice = dialog.select(kodi.string(30011), [kodi.string(30116), kodi.string(30117), kodi.string(30122)])
            if choice == 0:
                changed |= self._choose_hidden()
            elif choice == 1:
                changed |= self._reorder()
            else:
                break
        if changed:
            self._notify(kodi.string(30119))
            xbmc.executebuiltin('Container.Refresh')

    def _choose_hidden(self):
        entries, _ = self.menu_entries(include_hidden=True)
        state = self._state()
        menu = state.setdefault('menu', {})
        hidden = set(menu.get('hidden', []))
        labels = [e['title'] for e in entries]
        preselect = [i for i, e in enumerate(entries) if e['id'] not in hidden]
        chosen = xbmcgui.Dialog().multiselect(kodi.string(30116), labels, preselect=preselect)
        if chosen is None:
            return False
        menu['hidden'] = [e['id'] for i, e in enumerate(entries) if i not in chosen]
        self._save_state(state)
        return True

    def _reorder(self):
        changed = False
        while True:
            entries, _ = self.menu_entries(include_hidden=True)
            labels = [e['title'] for e in entries]
            index = xbmcgui.Dialog().select(kodi.string(30121), labels)
            if index < 0:
                return changed
            target = xbmcgui.Dialog().select(kodi.formatted(30118, labels[index]),
                                             ['%d. %s' % (i + 1, label) for i, label in enumerate(labels)],
                                             preselect=index)
            if target < 0 or target == index:
                continue
            order = [e['id'] for e in entries]
            moved = order.pop(index)
            order.insert(target, moved)
            state = self._state()
            state.setdefault('menu', {})['order'] = order
            self._save_state(state)
            changed = True

    def maintenance(self):
        """Settings > Maintenance buttons: confirm, clear, and say what it freed."""
        entry = maintenance.ACTIONS.get(self.params['what'])
        if entry is None:
            return
        string_id, action = entry
        label = kodi.string(string_id)
        question = kodi.formatted(30157, label)
        if not xbmcgui.Dialog().yesno(kodi.ADDON.getAddonInfo('name'), question):
            return
        freed = action()
        kodi.log('maintenance: cleared %s (%d bytes)' % (self.params['what'], freed))
        if freed:
            cleared = '%s, %s' % (label, maintenance.human_size(freed))
            message = kodi.formatted(30158, cleared)
        else:
            message = kodi.string(30159)
        self._notify(message)

    def reset_menu(self):
        state = self._state()
        state['menu'] = {'pinned': state.get('menu', {}).get('pinned', [])}
        self._save_state(state)
        self._notify(kodi.string(30119))

    def accounts_menu(self):
        self._end(False)
        self._choose_account(kodi.string(30108), allow_add=True)

    def _choose_account(self, heading, allow_add):
        accounts = auth.accounts()
        active = auth.active_account()[0]
        labels = [('* ' if key == active else '') + name for key, name in accounts]
        labels.append(('* ' if active is None else '') + kodi.string(30115))
        if allow_add:
            labels.append(kodi.string(30109))
            if accounts:
                labels.append(kodi.string(30043))
        choice = xbmcgui.Dialog().select(heading, labels)
        if choice < 0:
            return
        if choice < len(accounts):
            auth.set_active(accounts[choice][0])
        elif choice == len(accounts):
            auth.set_active(None)
        elif choice == len(accounts) + 1:
            self.sign_in()
            return
        else:
            self.sign_out()
            return
        xbmc.executebuiltin('Container.Refresh')

    def switch_account(self):
        self._choose_account(kodi.string(30042), allow_add=True)

    def sign_in(self):
        try:
            code = auth.request_device_code()
        except Exception as exc:  # network or OAuth errors
            self._notify(kodi.formatted(30113, exc), error=True)
            return
        token = self._wait_for_approval(code)
        if token:
            self._add_signed_in_account(token)

    def _wait_for_approval(self, code):
        """Show the device code until the viewer approves it; returns the token, or None after
        cancelling, an error or the code expiring (the viewer has been told why)."""
        expires_in = int(code.get('expires_in', 1800))
        interval = max(int(code.get('interval', 5)), 2)
        deadline = time.time() + expires_in
        message = _device_code_message(code)
        # Only of the address Google gave, as given; never of the stand-in in _device_code_message
        qr_png = qr.image(code['verification_url']) if code.get('verification_url') else None
        progress = qr.Dialog(qr_png) if qr_png else xbmcgui.DialogProgress()
        progress.create(kodi.string(30109), message)
        monitor = xbmc.Monitor()
        try:
            while time.time() < deadline:
                if progress.iscanceled() or monitor.abortRequested():
                    return None
                progress.update(int((deadline - time.time()) / float(expires_in) * 100), message)
                if monitor.waitForAbort(interval):
                    return None
                try:
                    token = auth.poll_token(code['device_code'])
                except auth.AuthError as exc:
                    self._notify(kodi.formatted(30113, exc), error=True)
                    return None
                if token:
                    return token
        finally:
            progress.close()
        self._notify(kodi.string(30130), error=True)
        return None

    def _add_signed_in_account(self, token):
        account_id = auth.add_account(token)
        name = InnerTube().account_name() or kodi.formatted(30131, len(auth.accounts()))
        auth.rename_account(account_id, name)
        self._notify(kodi.formatted(30112, name))
        xbmc.executebuiltin('Container.Refresh')

    def sign_out(self):
        accounts = auth.accounts()
        if not accounts:
            return
        if len(accounts) == 1:
            index = 0 if xbmcgui.Dialog().yesno(kodi.string(30043), accounts[0][1]) else -1
        else:
            index = xbmcgui.Dialog().select(kodi.string(30043), [name for _, name in accounts])
        if index < 0:
            return
        auth.remove_account(accounts[index][0])
        self._notify(kodi.string(30123))
        xbmc.executebuiltin('Container.Refresh')


def run(argv):
    kodi.refresh()  # the module may still be loaded from an earlier run (reuselanguageinvoker)
    Plugin(argv).dispatch()
