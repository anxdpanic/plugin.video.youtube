# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Version 7's bookmarks, to bring into version 8: its bookmarked channels become local subscriptions (see localsubs),
its bookmarked videos and playlists favourites (see favourites).

Version 7 kept them per account, in <add-on profile>/<account folder>/bookmarks.sqlite: a table storage_v2 of (key,
timestamp, value, size), each value a pickled string. That string is an item as JSON, {"type": "VideoItem" |
"DirectoryItem" | ..., "data": {its attributes}}: a video's "_video_id", "_name" and "_image", a channel's or
playlist's "_channel_id" or "_playlist_id". A channel bookmark not filled in yet is the string "None", its channel id
only in the key. Only strings are unpickled: anything else in a value is refused, so a file can't run code."""
import glob
import io
import json
import os
import pickle
import re
import sqlite3

from . import kodi

FILE = 'bookmarks.sqlite'
CHANNEL_ID = re.compile(r'^UC[\w-]{22}$')
VIDEO_ID = re.compile(r'^[\w-]{11}$')


class _StringsOnly(pickle.Unpickler):
    """Unpickles strings (and other plain values), never a class: those would run code."""

    def find_class(self, module, name):
        raise pickle.UnpicklingError('refused %s.%s' % (module, name))


def files(profile=None):
    """Version 7's bookmark files, one per account that had any."""
    return sorted(glob.glob(os.path.join(profile or kodi.PROFILE, '*', FILE)))


def rows(path):
    """(key, value) of every bookmark in a version 7 file, its value unpickled; a value that won't is left out."""
    connection = sqlite3.connect('file:%s?mode=ro' % path, uri=True)
    try:
        found = connection.execute('SELECT key, value FROM storage_v2').fetchall()
    finally:
        connection.close()
    kept = []
    for key, value in found:
        try:
            kept.append((key, _StringsOnly(io.BytesIO(value)).load()))
        except (pickle.UnpicklingError, EOFError, TypeError, ValueError) as exc:
            kodi.log('version 7 bookmark %s left out: %s' % (key, exc))
    return kept


def bookmark(key, value):
    """A version 7 bookmark as ('channel', {'id', 'title'}) for the local subscriptions, ('favourite', entry) for
    the favourites, or None for others (searches, custom bookmarks)."""
    if value in (None, 'None'):
        return ('channel', {'id': key, 'title': key}) if CHANNEL_ID.match(key or '') else None
    try:
        item = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None
    data = item.get('data') if isinstance(item, dict) else None
    if not isinstance(data, dict):
        return None
    return _from_data(item.get('type'), data)


def _from_data(item_type, data):
    title = data.get('_name') or ''
    thumb = data.get('_image') or ''
    channel_id = data.get('_channel_id') or ''
    if item_type in ('VideoItem', 'AudioItem') and VIDEO_ID.match(data.get('_video_id') or ''):
        return 'favourite', {'kind': 'video', 'id': data['_video_id'], 'title': title, 'thumb': thumb,
                             'channel': '', 'channel_id': channel_id}
    if item_type == 'DirectoryItem' and data.get('_playlist_id'):
        return 'favourite', {'kind': 'playlist', 'id': data['_playlist_id'], 'title': title, 'thumb': thumb,
                             'channel': '', 'channel_id': channel_id}
    if item_type == 'DirectoryItem' and CHANNEL_ID.match(channel_id):
        return 'channel', {'id': channel_id, 'title': title or channel_id}
    return None


def collect(paths):
    """The channels and favourites in version 7's bookmark files: ([{'id', 'title'}], [favourite entries]), each
    once."""
    channels, entries = {}, {}
    for path in paths:
        for key, value in rows(path):
            found = bookmark(key, value)
            if found and found[0] == 'channel':
                channel = found[1]
                if channels.get(channel['id'], {}).get('title', channel['id']) == channel['id']:
                    channels[channel['id']] = channel  # a named copy wins over an id-only one
            elif found:
                entries.setdefault((found[1]['kind'], found[1]['id']), found[1])
    return list(channels.values()), list(entries.values())
