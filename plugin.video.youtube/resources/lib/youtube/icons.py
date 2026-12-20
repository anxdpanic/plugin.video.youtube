# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Artwork for the plugin's own menu entries, from resources/media. The TV interface has its own icons."""
import os

from . import kodi

TV_INTERFACE = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', 'media', 'icon.png')
SETTINGS = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', 'media', 'icon_settings.png')

# The pinned main menu entry for Subscriptions' channels: an id of its own, as it opens FEsubscriptions' tabs.
SUBSCRIBED_CHANNELS = 'subscribed_channels'
# The main menu entry for the channels followed in the add-on (see localsubs).
LOCAL_SUBSCRIPTIONS = 'local_subscriptions'
# The main menu entry for the account's and the local subscriptions' uploads as one feed (see allsubs).
ALL_SUBSCRIPTIONS = 'all_subscriptions'
# A local feed pinned to the main menu: this and the feed's id (see localfeeds).
LOCAL_FEED = 'local_feed:'
# The main menu entry for the channels, playlists and videos kept in the add-on (see favourites).
FAVOURITES = 'favourites'
# The account's own uploads (YouTube's My videos page), listed at the top of Library.
YOUR_VIDEOS = 'FEmy_videos'

# Guide entries by id, then by words in their icon type -> image in resources/media.
BY_ID = {'search': 'search.png', 'shorts': 'shorts.png', 'FEwhat_to_watch': 'home.png', 'FEtopics': 'home.png',
         'FEsubscriptions': 'new_uploads.png', 'FEhistory': 'history.png', 'FElibrary': 'playlist.png',
         YOUR_VIDEOS: 'new_uploads.png',
         'FEmy_youtube': 'playlist.png', 'FEplaylist_aggregation': 'playlist.png', 'FEtrending': 'trending.png',
         'VLWL': 'watch_later.png', 'VLLL': 'likes.png', SUBSCRIBED_CHANNELS: 'channels.png',
         LOCAL_SUBSCRIPTIONS: 'channels.png', ALL_SUBSCRIPTIONS: 'new_uploads.png', FAVOURITES: 'likes.png'}
BY_TYPE = (('WHAT_TO_WATCH', 'home.png'), ('HOME', 'home.png'), ('SUBSCRIPTION', 'new_uploads.png'),
           ('HISTORY', 'history.png'), ('WATCH_LATER', 'watch_later.png'), ('LIKE', 'likes.png'),
           ('LIBRARY', 'playlist.png'), ('PLAYLIST', 'playlist.png'), ('BOOKMARK', 'playlist.png'),
           ('TRENDING', 'trending.png'), ('FIRE', 'trending.png'), ('LIVE', 'live.png'),
           ('SEARCH', 'search.png'), ('SHORTS', 'shorts.png'))


def media(name):
    return kodi.icon_path(name)


def menu_entry(entry, fallback):
    """The image for a guide entry, or `fallback` (a Kodi default icon) when none fits."""
    name = BY_ID.get(entry['id'])
    if not name:
        icon_type = (entry.get('icon') or '').upper()
        name = next((n for word, n in BY_TYPE if word in icon_type), None)
    return media(name) if name else fallback
