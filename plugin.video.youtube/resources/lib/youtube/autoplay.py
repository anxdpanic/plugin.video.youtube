# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Auto-play suggested videos (an option, off by default): after a video, YouTube's own "up next" one, as the apps
do. The TV client's watch-next answer names it (signed in, the account's own pick): the autoplay set in NORMAL mode;
the LOOP_ONE set only repeats the video.

Kodi goes on to a queued video only when the one playing was itself started from its video playlist. So while a
video plays from that playlist as its last item, its up-next video is added there, and Kodi goes straight on to it,
showing it as next. A video played on its own (from a listing, a link, the TV interface) has nothing to add to:
once it plays to its end and nothing follows, the playlist is started with its up-next video, and from then on each
video queues the next. A playlist the viewer started is only added to at its last video.

Lives in the service: queue_after when one of the add-on's videos starts, after_ending when one plays to its end."""
import json
import threading

import xbmc
import xbmcgui

from . import http, innertube, kodi, parser, related

SETTING = 'autoplay_suggested'
RECENT = 20  # videos remembered as played, so up-next suggestions don't go round in a loop
_recent = []
_lock = threading.Lock()


def wanted():
    return kodi.setting_bool(SETTING)


def up_next_ids(resp):
    """The videos a watch-next answer suggests playing next, YouTube's pick first, each once."""
    sets = (resp.get('contents', {}).get('singleColumnWatchNextResults', {}).get('autoplay', {})
            .get('autoplay', {}).get('sets', []))
    found = []
    for autoplay_set in sets:
        if autoplay_set.get('mode', 'NORMAL') != 'NORMAL':
            continue
        for node in parser.walk_dicts(autoplay_set):
            video_id = (node.get('watchEndpoint') or {}).get('videoId')
            if video_id and video_id not in found:
                found.append(video_id)
    return found


def pick(candidates, playing):
    """The first suggestion that isn't the video playing or one played lately; None when there's none."""
    return next((video_id for video_id in candidates if video_id != playing and video_id not in _recent), None)


def remember(video_id):
    with _lock:
        if video_id in _recent:
            _recent.remove(video_id)
        _recent.append(video_id)
        del _recent[:-RECENT]


def tile_of(resp, video_id):
    """The suggested video's tile among the answer's related videos (for its title and picture), or None."""
    page = parser.parse_page(resp)
    return next((item for shelf in page['shelves'] for item in shelf['items']
                 if item['kind'] == 'video' and item.get('id') == video_id), None)


def up_next(video_id, api=None):
    """(video id, tile or None) of the video to play after `video_id`, or None."""
    try:
        resp = (api or innertube.InnerTube(priority=http.BACKGROUND)).next(video_id)
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log('autoplay: no watch-next answer for %s: %s' % (video_id, exc))
        return None
    chosen = pick(up_next_ids(resp), video_id)
    if not chosen:
        kodi.log('autoplay: nothing suggested after %s' % video_id)
        return None
    return chosen, tile_of(resp, chosen)


def play_url(video_id):
    """The plugin's play address for a video (router.url_for('play', v=...); the service doesn't load the router)."""
    return 'plugin://%s/play/?v=%s' % (kodi.ADDON_ID, video_id)


def list_item(video_id, tile):
    """Kodi's playlist entry for the suggested video, named and pictured from its tile when there is one."""
    li = xbmcgui.ListItem(tile['title'] if tile else video_id, offscreen=True)
    thumb = (tile or {}).get('thumb') or 'https://i.ytimg.com/vi/%s/mqdefault.jpg' % video_id
    li.setArt({'thumb': thumb, 'icon': thumb})
    li.setProperty('IsPlayable', 'true')
    return li


def playlist_place():
    """(position, size) of what plays in Kodi's video playlist, or None when it isn't playing from there."""
    players = _rpc('Player.GetActivePlayers') or []
    video = next((p for p in players if p.get('type') == 'video'), None)
    if not video:
        return None
    props = _rpc('Player.GetProperties', playerid=video['playerid'], properties=['playlistid', 'position']) or {}
    if props.get('playlistid') != xbmc.PLAYLIST_VIDEO or props.get('position', -1) < 0:
        return None
    return props['position'], xbmc.PlayList(xbmc.PLAYLIST_VIDEO).size()


def _rpc(method, **params):
    reply = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                                                        'params': params})))
    return reply.get('result')


def queue_after(video_id):
    """Called by the service when one of the add-on's videos starts: in its own thread, while it plays from Kodi's
    video playlist as its last item, add its up-next video there."""
    remember(video_id)
    if wanted():
        threading.Thread(target=_queue, args=(video_id,), name='youtube-autoplay', daemon=True).start()


def _queue(video_id):
    place = playlist_place()
    if place is None or place[0] != place[1] - 1:
        return  # played on its own (see after_ending), or a playlist with more to come
    found = up_next(video_id)
    if found:
        kodi.log('autoplay: queued %s after %s' % (found[0], video_id))
        xbmc.PlayList(xbmc.PLAYLIST_VIDEO).add(play_url(found[0]), list_item(*found))


def after_ending(video_id):
    """Called by the service when one of the add-on's videos plays to its end: in its own thread, once nothing
    follows, start Kodi's video playlist with its up-next video."""
    threading.Thread(target=_play_when_quiet, args=(video_id,), name='youtube-autoplay', daemon=True).start()


def _play_when_quiet(video_id):
    if not related.nothing_follows():
        return
    found = up_next(video_id)
    if not found:
        return
    kodi.log('autoplay: playing %s after %s' % (found[0], video_id))
    playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
    playlist.clear()
    playlist.add(play_url(found[0]), list_item(*found))
    xbmc.Player().play(playlist)
