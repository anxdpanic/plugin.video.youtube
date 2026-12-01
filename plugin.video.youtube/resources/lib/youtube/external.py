# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""External players: programs Kodi hands videos to, set up in its playercorefactory.xml (MPV, say). They are
given a video's YouTube address, which they play themselves (MPV through yt-dlp). The add-on's own stream,
a DASH manifest from its local service, takes them a long while to start, if they start at all."""
import json

import xbmc
import xbmcgui

from . import kodi

WATCH_URL = 'https://www.youtube.com/watch?v=%s'
KODI_PLAYER = 'VideoPlayer'  # Kodi's own video player


def watch_url(video_id):
    return WATCH_URL % video_id


def players():
    """The names of the external players Kodi has for video. Asked for video players, Kodi 21 lists only its
    own, so every player is asked for."""
    result = _rpc('Player.GetPlayers', {'media': 'all'}).get('result') or []
    return [p['name'] for p in result if p.get('type') == 'external' and p.get('playsvideo')]


def choose(names):
    """The player to use: the only one, else the viewer's choice; None when there's none or it's cancelled."""
    if len(names) < 2:
        return names[0] if names else None
    index = xbmcgui.Dialog().select(kodi.string(30299), names)
    return names[index] if index >= 0 else None


def play(video_id, player):
    """Have `player` play the video from its YouTube address."""
    _rpc('Player.Open', {'item': {'file': watch_url(video_id)}, 'options': {'playername': player}})


def play_with_kodi(url):
    """Have Kodi's own player play `url`, even when Kodi plays videos with an external player by default."""
    _rpc('Player.Open', {'item': {'file': url}, 'options': {'playername': KODI_PLAYER}})


def _rpc(method, params):
    reply = xbmc.executeJSONRPC(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}))
    try:
        return json.loads(reply)
    except ValueError:
        kodi.log('%s: no JSON in the reply: %r' % (method, reply))
        return {}
