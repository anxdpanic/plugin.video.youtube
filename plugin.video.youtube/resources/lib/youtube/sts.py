# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV player script's signatureTimestamp, for the history's stats addresses (see InnerTube.player_tracking).

YouTube refuses some signed-in accounts' TV player requests ("The page needs to be reloaded.") unless they carry
the timestamp of the player it prescribes them. Since late 2026 that can be a "tcl" variant of the TV player,
whose timestamp has 8 digits: the usual 5 with 001 after them. Sent to an account YouTube doesn't hold to it, it
does no harm. The add-on never plays from that player, so only the timestamp is read, not its signature code."""
import re

from . import http, kodi

TV_PAGE = 'https://www.youtube.com/tv'
TCL_SCRIPT = 'https://www.youtube.com/s/player/%s/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js'
PLAYER_ID = re.compile(r'/s/player/([\w-]+)/')
TIMESTAMP = re.compile(r'(?:signatureTimestamp|sts)\s*:\s*(\d{8})\b')
CACHE_KEY = 'tv_signature_timestamp'
CACHE_TTL = 86400  # a player version lasts days; a day-old timestamp is still accepted while it does


def player_id(page):
    """The player version the TV page loads ('05692067'), or None."""
    found = PLAYER_ID.search(page)
    return found.group(1) if found else None


def timestamp_in(script):
    """The 8-digit signatureTimestamp a tcl player script declares, or None."""
    found = TIMESTAMP.search(script)
    return int(found.group(1)) if found else None


def _read(url, ua):
    _, body = http.request(url, headers={'User-Agent': ua}, timeout=30, priority=http.BACKGROUND)
    return body.decode('utf-8', 'replace')


def _fetch(ua):
    version = player_id(_read(TV_PAGE, ua))
    if not version:
        kodi.log('no TV player version on %s' % TV_PAGE)
        return None
    return timestamp_in(_read(TCL_SCRIPT % version, ua))


def tv_signature_timestamp(ua):
    """The TV player's 8-digit signatureTimestamp, read as `ua` at most once a day; None when it can't be read."""
    cached = kodi.Cache.get(CACHE_KEY, CACHE_TTL)
    if cached:
        return cached
    try:
        timestamp = _fetch(ua)
    except http.HTTPError as exc:
        kodi.log('could not read the TV player signatureTimestamp: %s' % exc)
        return None
    if timestamp:
        kodi.Cache.set(CACHE_KEY, timestamp)
    return timestamp
