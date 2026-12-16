# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV player script: its address and its signatureTimestamp.

YouTube refuses some signed-in accounts' TV player requests ("The page needs to be reloaded.") unless they carry
the timestamp of the player it prescribes them. Since late 2026 that can be a "tcl" variant of the TV player,
whose timestamp has 8 digits: the usual 5 with 001 after them. Sent to an account YouTube doesn't hold to it, it
does no harm. The history's stats addresses need only the timestamp (see InnerTube.player_tracking); playing
from the TV player through inputstream.sabr also needs the script's address, from which inputstream.sabr
solves the stream address's n (see InnerTube.player_tv)."""
import re

from . import http, kodi

TV_PAGE = 'https://www.youtube.com/tv'
TCL_SCRIPT = 'https://www.youtube.com/s/player/%s/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js'
PLAYER_ID = re.compile(r'/s/player/([\w-]+)/')
TIMESTAMP = re.compile(r'(?:signatureTimestamp|sts)\s*:\s*(\d{8})\b')
CACHE_KEY = 'tv_player'
CACHE_TTL = 86400  # a player version lasts days; a day-old timestamp is still accepted while it does


def player_id(page):
    """The player version the TV page loads ('05692067'), or None."""
    found = PLAYER_ID.search(page)
    return found.group(1) if found else None


def timestamp_in(script):
    """The 8-digit signatureTimestamp a tcl player script declares, or None."""
    found = TIMESTAMP.search(script)
    return int(found.group(1)) if found else None


def _read(url, ua, priority):
    _, body = http.request(url, headers={'User-Agent': ua}, timeout=30, priority=priority)
    return body.decode('utf-8', 'replace')


def _fetch(ua, priority):
    """{'url': the tcl TV player's address, 'timestamp': its signatureTimestamp}, or None."""
    version = player_id(_read(TV_PAGE, ua, priority))
    if not version:
        kodi.log('no TV player version on %s' % TV_PAGE)
        return None
    url = TCL_SCRIPT % version
    timestamp = timestamp_in(_read(url, ua, priority))
    return {'url': url, 'timestamp': timestamp} if timestamp else None


def tv_player(ua, priority=http.BACKGROUND):
    """The TV player's tcl script address and its 8-digit signatureTimestamp, read as `ua` at most once a day:
    (address, timestamp), or (None, None) when they can't be read."""
    player = kodi.LastingCache.get(CACHE_KEY, CACHE_TTL)
    if not player:
        try:
            player = _fetch(ua, priority)
        except http.HTTPError as exc:
            kodi.log('could not read the TV player: %s' % exc)
            return None, None
        if not player:
            return None, None
        kodi.LastingCache.set(CACHE_KEY, player)
    return player['url'], player['timestamp']


def tv_signature_timestamp(ua):
    """The TV player's 8-digit signatureTimestamp (see tv_player); None when it can't be read."""
    return tv_player(ua)[1]
