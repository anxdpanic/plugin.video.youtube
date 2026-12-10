# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Favourites: channels, playlists and videos kept in the add-on rather than on a YouTube account, as local
subscriptions are, so a guest can keep them too. They are kept in the Kodi profile, shared by every account, newest
first. An entry is {'kind': 'channel' | 'playlist' | 'video', 'id', 'title', 'thumb', 'channel', 'channel_id'}: a
channel's id is its UC... id, a playlist's its playlist id, a video's its video id."""
from . import kodi, parser

STORE = 'favourites.json'
KINDS = ('channel', 'playlist', 'video')  # the order they're listed in


def entries():
    """Every favourite, newest first."""
    return list(_load())


def kept_keys():
    """{(kind, id)} of every favourite, for menus to tell Add from Remove."""
    return {(entry['kind'], entry['id']) for entry in _load()}


def add(entry):
    """Keep `entry` (see the module), first; False when it's kept already."""
    kept = _load()
    if any((e['kind'], e['id']) == (entry['kind'], entry['id']) for e in kept):
        return False
    fields = ('kind', 'id', 'title', 'thumb', 'channel', 'channel_id')
    _save([{key: entry.get(key) or '' for key in fields}] + kept)
    return True


def remove(kind, entry_id):
    """Let a favourite go; False when there was none."""
    kept = _load()
    left = [e for e in kept if (e['kind'], e['id']) != (kind, entry_id)]
    if len(left) == len(kept):
        return False
    _save(left)
    return True


def as_item(entry):
    """A favourite as the parser's item, to list as any other."""
    if entry['kind'] == 'channel':
        return parser.channel_item(entry['id'], entry['title'], entry['thumb'])
    if entry['kind'] == 'playlist':
        item = parser._item_base('playlist', entry['title'], entry['thumb'],
                                 {'type': 'browse', 'browse_id': 'VL' + entry['id']})
    else:
        item = parser._item_base('video', entry['title'], entry['thumb'],
                                 {'type': 'video', 'video_id': entry['id']})
    item.update(id=entry['id'], channel=entry['channel'], channel_id=entry['channel_id'])
    return item


def by_kind(kept):
    """`kept` entries grouped as they're listed: channels, then playlists, then videos, each newest first."""
    return [entry for kind in KINDS for entry in kept if entry['kind'] == kind]


def _load():
    return kodi.load_json(STORE, {}).get('items', [])


def _save(kept):
    kodi.save_json(STORE, {'items': kept})
