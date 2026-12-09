# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The local subscriptions' feed: the newest uploads of the channels followed in the add-on (see localsubs), newest
first, as Subscriptions lists an account's. Each channel's come from YouTube's feed of it
(https://www.youtube.com/feeds/videos.xml?channel_id=...): its 15 newest uploads, with the time each was published,
their descriptions, views and thumbnails, in a small reply that needs no sign-in.

www.youtube.com takes about one request a second (see broker), so a long list of channels can't be read when the
feed is opened: 1,000 channels would take a quarter of an hour. The service reads them instead (Refresher), one at
a time at background pace, those never read first, then any not read for REFRESH, and keeps what each gave in
STORE; New uploads lists what's kept. A short list's channels never read yet are read as it opens."""
import time
import xml.etree.ElementTree as ET

from . import http, kodi, tasks

FEED_URL = 'https://www.youtube.com/feeds/videos.xml?channel_id=%s'
STORE = 'local_feed.json'
REFRESH = 1800  # seconds before a channel's uploads are read again
READ_AT_OPEN = 15  # channels never read that the feed reads as it opens, rather than leaving them to the service
WORKERS = 4
NS = {'atom': 'http://www.w3.org/2005/Atom', 'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}


def parse(body):
    """A channel feed's videos: [{'id', 'title', 'published' (ISO 8601), 'channel', 'channel_id', 'thumb',
    'description', 'views', 'short'}], as the feed lists them (newest first)."""
    root = ET.fromstring(body)
    return [_video(entry) for entry in root.findall('atom:entry', NS)]


def _video(entry):
    group = entry.find('media:group', NS)
    thumb = group.find('media:thumbnail', NS) if group is not None else None
    stats = group.find('media:community/media:statistics', NS) if group is not None else None
    link = entry.find('atom:link', NS)
    return {'id': entry.findtext('yt:videoId', '', NS), 'title': entry.findtext('atom:title', '', NS),
            'published': entry.findtext('atom:published', '', NS),
            'channel': entry.findtext('atom:author/atom:name', '', NS),
            'channel_id': entry.findtext('yt:channelId', '', NS),
            'thumb': thumb.get('url', '') if thumb is not None else '',
            'description': group.findtext('media:description', '', NS) if group is not None else '',
            'views': int(stats.get('views') or 0) if stats is not None else 0,
            'short': '/shorts/' in (link.get('href', '') if link is not None else '')}


def read_channel(channel_id, priority=http.FOREGROUND):
    """A channel's newest uploads (see parse), read from its feed now."""
    url = FEED_URL % channel_id
    _, body = http.request(url, priority=priority)
    try:
        return parse(body)
    except ET.ParseError as exc:  # not a feed (an error page): counted as a failed read
        raise http.HTTPError(0, body[:200], url) from exc


def kept():
    """{channel id: {'read': when, 'videos': its uploads}} as read so far."""
    return kodi.load_json(STORE, {}).get('channels', {})


def keep(results, now=None):
    """Store channels' uploads just read ({channel id: videos}), with what's kept already."""
    channels = kept()
    for channel_id, videos in results.items():
        channels[channel_id] = {'read': now or time.time(), 'videos': videos}
    kodi.save_json(STORE, {'channels': channels})


def due(channel_ids, channels, now=None):
    """The followed channels to read next: those never read, then those not read for REFRESH, stalest first."""
    now = now or time.time()
    never = [c for c in channel_ids if c not in channels]
    stale = sorted((c for c in channel_ids if c in channels and now - channels[c]['read'] >= REFRESH),
                   key=lambda c: channels[c]['read'])
    return never + stale


def newest(channel_ids, channels):
    """The followed channels' kept uploads, newest first."""
    videos = [video for channel_id in channel_ids for video in channels.get(channel_id, {}).get('videos', [])]
    return sorted(videos, key=lambda video: video['published'], reverse=True)


def read_unread(channel_ids, read=read_channel):
    """Read the channels never read yet, when there are at most READ_AT_OPEN of them (a longer list is the
    service's to read), and keep what they gave. Returns the channels kept after it."""
    channels = kept()
    unread = [c for c in channel_ids if c not in channels]
    if unread and len(unread) <= READ_AT_OPEN:
        found = tasks.run_parallel(unread, read, WORKERS, 'youtube-localfeed', 'feed')
        if found:
            keep(found)
            channels = kept()
    return channels


class Refresher:
    """Lives in the service: on each tick, reads the one followed channel that's most due (see due) at background
    pace, and keeps what it gave. A failed read is tried again REFRESH later, as a read one would be."""

    def __init__(self, followed, read=read_channel):
        self.followed = followed  # returns the followed channels' ids
        self.read = read

    def tick(self, now=None):
        todo = due(self.followed(), kept(), now)
        if not todo:
            return None
        channel_id = todo[0]
        try:
            videos = self.read(channel_id, http.BACKGROUND)
        except http.HTTPError as exc:
            kodi.log('no feed for %s yet: %s' % (channel_id, exc))
            videos = kept().get(channel_id, {}).get('videos', [])
        keep({channel_id: videos}, now)
        return channel_id
