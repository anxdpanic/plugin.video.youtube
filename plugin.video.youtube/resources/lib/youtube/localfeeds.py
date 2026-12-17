# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Local feeds: named groups of channels made in the add-on, such as "Music", each listing its channels' newest uploads
together (see localfeed), as New uploads lists the local subscriptions'. A channel can be in any number of feeds, and
needn't be a local subscription. Kept in the Kodi profile, shared by every account, as local subscriptions are."""
import time

from . import kodi

STORE = 'local_feeds.json'


def feeds():
    """The feeds, [{'id', 'name', 'channels': [{'id', 'title'}]}], by name."""
    return sorted(_load(), key=lambda feed: feed['name'].lower())


def get(feed_id):
    """The feed with this id, or None."""
    return next((feed for feed in _load() if feed['id'] == feed_id), None)


def channel_ids(feed_id):
    """The ids of a feed's channels, as added; none for a feed that's gone."""
    feed = get(feed_id)
    return [channel['id'] for channel in feed['channels']] if feed else []


def all_channel_ids():
    """The ids of every feed's channels, each once."""
    seen = []
    for feed in _load():
        seen.extend(channel['id'] for channel in feed['channels'] if channel['id'] not in seen)
    return seen


def containing(channel_id):
    """The ids of the feeds a channel is in."""
    return {feed['id'] for feed in _load() if any(c['id'] == channel_id for c in feed['channels'])}


def create(name, now=None):
    """Make an empty feed; returns its id."""
    kept = _load()
    feed_id = '%x' % int((now or time.time()) * 1000)
    while any(feed['id'] == feed_id for feed in kept):
        feed_id += '0'
    _save(kept + [{'id': feed_id, 'name': name, 'channels': []}])
    return feed_id


def rename(feed_id, name):
    _change(feed_id, lambda feed: feed.update(name=name))


def delete(feed_id):
    _save([feed for feed in _load() if feed['id'] != feed_id])


def set_membership(channel_id, title, wanted):
    """Put a channel in exactly the feeds whose ids are in `wanted`, taking it out of the others."""
    kept = _load()
    for feed in kept:
        listed = any(c['id'] == channel_id for c in feed['channels'])
        if feed['id'] in wanted and not listed:
            feed['channels'].append({'id': channel_id, 'title': title or channel_id})
        elif feed['id'] not in wanted and listed:
            feed['channels'] = [c for c in feed['channels'] if c['id'] != channel_id]
    _save(kept)


def _change(feed_id, change):
    kept = _load()
    for feed in kept:
        if feed['id'] == feed_id:
            change(feed)
    _save(kept)


def _load():
    return kodi.load_json(STORE, {}).get('feeds', [])


def _save(kept):
    kodi.save_json(STORE, {'feeds': kept})
