# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Channel banners, used as fanart for a channel's videos, and channel avatars, for lists of channels known
only by id and name (local subscriptions). List tiles don't carry banners, so the banners of channels not
seen before are looked up (from each channel's small About page, which has the avatar too) before a
listing is drawn, and remembered for a week. Only the addresses are kept: Kodi fetches and caches the
images. Avatars aren't looked up ahead: a list points Kodi at the service's /avatar/<channel id>, which
looks the channel up when Kodi first draws its tile and sends Kodi on to the picture.

A list of every subscribed channel can name a thousand of them, far more than YouTube answers in one
burst (on a test with 995, about 45 got through before the rest were refused). Such a list looks up one
batch while it loads and queues the rest for the background service, which works through them a few at
a time."""
import time

import xbmcgui

from . import http, kodi, parser, tasks
from .innertube import InnerTube, InnerTubeError

AVATAR_PATH = '/avatar/'  # the service's address for a channel's avatar, + the channel id
STORE = 'channel_art.json'
QUEUE = 'banner_queue.json'
TTL = 7 * 86400
WORKERS = 16
BATCH = 24  # banners a listing looks up while it loads
PER_TICK = 3  # banners the service looks up each time round its loop (every 5 s)


def _fresh(entries):
    now = time.time()
    return {k: v for k, v in entries.items() if isinstance(v, dict) and now - v.get('ts', 0) < TTL}


class Banners:
    def __init__(self):
        self._entries = None
        self.missing = []  # channel ids asked for that have no remembered banner

    def _load(self):
        if self._entries is None:
            self._entries = _fresh(kodi.load_json(STORE, {}))
        return self._entries

    def get(self, channel_id):
        """The remembered banner, '' when the channel has none or it isn't known yet."""
        if not (channel_id or '').startswith('UC'):
            return ''
        entry = self._load().get(channel_id)
        if entry is None:
            if channel_id not in self.missing:
                self.missing.append(channel_id)
            return ''
        return parser.larger_art(entry['url'])  # at the width image_quality asks for now

    def avatar(self, channel_id):
        """The remembered avatar, '' when the channel has none or it isn't known yet."""
        return (self._load().get(channel_id) or {}).get('avatar', '')

    def remember(self, channel_id, url, avatar=None):
        """Keep a channel's banner, and its avatar when given (else the one kept already, if any)."""
        if not (channel_id or '').startswith('UC'):
            return
        if channel_id in self.missing:
            self.missing.remove(channel_id)
        entries = self._load()
        kept = entries.get(channel_id)
        entry = _entry(url, avatar, kept)
        if kept and _same(kept, entry):
            return
        entries[channel_id] = entry
        self._save()

    def _save(self):
        # Another listing may have added banners since this one loaded them.
        stored = _fresh(kodi.load_json(STORE, {}))
        stored.update(self._entries or {})
        kodi.save_json(STORE, stored)

    def unknown(self, channel_ids):
        entries = self._load()
        return [c for c in dict.fromkeys(channel_ids) if (c or '').startswith('UC') and c not in entries]

    def avatar_address(self, channel_id):
        """Where Kodi gets a channel's avatar for a list: the service's address for it, which looks the
        avatar up when Kodi first draws it (Kodi then keeps the image under that address), or without the
        service, the remembered one."""
        port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
        if port:
            return 'http://127.0.0.1:%s%s%s' % (port, AVATAR_PATH, channel_id)
        return self.avatar(channel_id)

    def look_up_avatar(self, channel_id, fetch=None):
        """A channel's avatar, looked up (with its banner) when it isn't remembered yet."""
        if 'avatar' not in self._load().get(channel_id, {}):
            art = (fetch or about_art_fetcher())(channel_id)
            self.remember(channel_id, art['banner'], art['avatar'])
        return self.avatar(channel_id)

    def fetch_all(self, channel_ids, fetch=None):
        """Look up these channels' banners in parallel and remember them. Returns how many were found."""
        return self._look_up(self.unknown(channel_ids), fetch)

    def _look_up(self, todo, fetch=None):
        """Read these channels' About pages in parallel and remember their art. `fetch` takes a channel id
        and returns {'banner', 'avatar'}. Returns how many had a banner."""
        total = len(todo)
        if not todo:
            return 0
        found = tasks.run_parallel(todo, fetch or about_art_fetcher(), WORKERS, 'youtube-art', 'banner')
        if found:
            entries = self._load()
            for channel_id, art in found.items():
                entries[channel_id] = _entry(art['banner'], art['avatar'])
                if channel_id in self.missing:
                    self.missing.remove(channel_id)
            self._save()
        kodi.log('looked up %d of %d channel banners' % (len(found), total))
        return len([a for a in found.values() if a['banner']])

    def fetch_batch(self, channel_ids):
        """Look up the first BATCH unknown banners now and queue the rest for the service."""
        todo = self.unknown(channel_ids)
        self.fetch_all(todo[:BATCH])
        queue_lookups(todo[BATCH:])


def _entry(url, avatar=None, kept=None):
    """A stored entry: the banner, the avatar when known (given, or kept from before), and when."""
    entry = {'url': url or '', 'ts': time.time()}
    if avatar is not None:
        entry['avatar'] = avatar or ''
    elif kept and 'avatar' in kept:
        entry['avatar'] = kept['avatar']
    return entry


def _same(kept, entry):
    """Whether a new entry says nothing the kept one doesn't."""
    return all(kept.get(key) == value for key, value in entry.items() if key != 'ts')


def channel_art(resp):
    """{'banner', 'avatar'} from a channel's About page."""
    return {'banner': parser.channel_banner(resp), 'avatar': parser.channel_avatar(resp)}


def about_art_fetcher(priority=http.FOREGROUND):
    """A lookup of one channel's art from its About tab: channel id -> {'banner', 'avatar'}."""
    api = InnerTube(priority=priority)
    return lambda channel_id: channel_art(api.channel_about(channel_id))


def queue_lookups(channel_ids):
    """Add channels to the service's queue of banners to look up, after those already in it."""
    if not channel_ids:
        return
    queue = kodi.load_json(QUEUE, [])
    kodi.save_json(QUEUE, list(dict.fromkeys(queue + list(channel_ids))))


def _about_art(channel_id):
    """A channel's art from its About tab, asked for at background priority."""
    return about_art_fetcher(http.BACKGROUND)(channel_id)


class Backfill:
    """Lives in the service: looks up the queued channels' art PER_TICK at a time, one after another, so a
    long list of channels gets its banners and avatars without a burst. A failed lookup stays queued for
    the next tick."""

    def __init__(self, fetch=_about_art):
        self.fetch = fetch

    def tick(self):
        queue = kodi.load_json(QUEUE, [])
        if not queue:
            return
        banners = Banners()
        todo = banners.unknown(queue)
        for channel_id in todo[:PER_TICK]:
            try:
                art = self.fetch(channel_id)
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('no banner for %s yet: %s' % (channel_id, exc))
                break
            banners.remember(channel_id, art['banner'], art['avatar'])
        self._drop_known(banners)

    @staticmethod
    def _drop_known(banners):
        """Keep only the channels still unknown; a listing may have queued more meanwhile."""
        queue = kodi.load_json(QUEUE, [])
        left = banners.unknown(queue)
        if left != queue:
            kodi.save_json(QUEUE, left)
