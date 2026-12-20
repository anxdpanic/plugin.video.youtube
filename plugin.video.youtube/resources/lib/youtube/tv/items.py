# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV window's tiles and rail entries, from the parser's items and the guide's entries."""
import os

import xbmcgui

from .. import icons, kodi, relay, router

LIVE_COLOR = 'FFD6304A'
BADGE_COLOR = 'E6000000'
ICONS = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', 'media')
NOW_PLAYING = 'now_playing'  # the rail's first entry while one of the add-on's videos plays

# Guide entries by id, then by words in their icon type -> rail icon.
ICON_BY_ID = {'search': 'search', 'shorts': 'shorts', 'FEwhat_to_watch': 'home', 'FEtopics': 'home',
              'FEsubscriptions': 'subscriptions', 'FElibrary': 'library', 'FEmy_youtube': 'library',
              'FEhistory': 'history', icons.SUBSCRIBED_CHANNELS: 'subscriptions',
              icons.LOCAL_SUBSCRIPTIONS: 'subscriptions', icons.ALL_SUBSCRIPTIONS: 'subscriptions',
              icons.FAVOURITES: 'library'}
ICON_BY_TYPE = (('WHAT_TO_WATCH', 'home'), ('HOME', 'home'), ('SUBSCRIPTION', 'subscriptions'),
                ('BOOKMARK', 'library'), ('LIBRARY', 'library'), ('HISTORY', 'history'), ('MUSIC', 'music'),
                ('BROADCAST', 'podcasts'), ('PODCAST', 'podcasts'), ('GAMING', 'gaming'), ('NEWS', 'news'),
                ('CLAPPERBOARD', 'movies'), ('MOVIE', 'movies'), ('LIVE', 'live'), ('TROPHY', 'sports'),
                ('SPORT', 'sports'), ('SEARCH', 'search'), ('SHORTS', 'shorts'), ('ACCOUNT', 'account'),
                ('SETTINGS', 'settings'))


def short_count(value):
    """123456 -> '123K', 1234567 -> '1.2M', as the TV app writes view counts."""
    for limit, suffix in ((1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if value >= limit:
            number = value / limit
            text = ('%.1f' % number).rstrip('0').rstrip('.') if number < 10 else '%d' % number
            return text + suffix
    return str(value)


def icon(name):
    return os.path.join(ICONS, 'icon_%s.png' % name)


def rail_icon(entry):
    name = ICON_BY_ID.get(entry['id'])
    if not name:
        icon_type = (entry.get('icon') or '').upper()
        name = next((n for word, n in ICON_BY_TYPE if word in icon_type), 'topic')
    return icon(name)


def now_playing_entry():
    return {'id': NOW_PLAYING, 'title': kodi.string(30308), 'target': {'type': NOW_PLAYING}, 'thumb': ''}


def rail_item(entry):
    li = xbmcgui.ListItem(entry['title'], offscreen=True)
    thumb = entry.get('thumb')
    if entry['id'] == NOW_PLAYING:
        li.setProperty('wave', '1')  # the layout draws moving bars for it instead of a picture
    elif thumb and (entry.get('pinned') or entry.get('channel')):
        relay.set_art(li, {'icon': thumb})
        li.setProperty('round', '1')
    else:
        relay.set_art(li, {'icon': entry.get('art') or rail_icon(entry)})
    li.setProperty('tint', 'FFFFFFFF')
    return li


def video_tile(item, known, threshold, fanart=''):
    """A video's tile; `known` is what its watch page said (descriptions store), if it was read, and
    `fanart` its channel's banner, when known.

    Not offscreen: the window's worker threads set its plot and progress while it is shown, and an
    offscreen item skips Kodi's GUI lock, so those writes would race the render thread and crash Kodi."""
    li = xbmcgui.ListItem(item['title'])
    known = known or {}
    meta = [item['channel']]
    if item['views']:
        meta.append(kodi.formatted(30304 if item['live'] else 30303, short_count(item['views'])))
    if item['published']:
        meta.append(item['published'])
    li.setLabel2(' • '.join(m for m in meta if m))
    relay.set_art(li, {'thumb': item['thumb'], 'fanart': fanart or item['thumb']})
    li.setProperty('plot', router.video_plot(item, known, threshold))
    router.set_properties(li, router.fact_properties(item, known))
    if item['live']:
        li.setProperty('badge', kodi.string(30127))
        li.setProperty('badge_color', LIVE_COLOR)
    elif item.get('upcoming'):
        li.setProperty('badge', kodi.string(30168))
        li.setProperty('badge_color', BADGE_COLOR)
    elif item['duration']:
        li.setProperty('badge', router.format_time(item['duration']))
        li.setProperty('badge_color', BADGE_COLOR)
    if item['watched_pct'] > 0:
        li.setProperty('progress', str(min(item['watched_pct'], 100)))
    return li


def folder_tile(item, avatar=False, fanart=''):
    """A channel, playlist or other page; `avatar` shows its picture round, as for a channel, and `fanart`
    is a channel's banner, when known."""
    li = xbmcgui.ListItem(item['title'], offscreen=True)
    lines = [line for line in item['plot_lines'] if line]
    li.setLabel2(lines[0] if lines else '')
    relay.set_art(li, {'thumb': item.get('thumb') or icon('topic'), 'fanart': fanart or item.get('thumb') or ''})
    li.setProperty('plot', '\n'.join(lines + ([' • '.join(item['badges'])] if item['badges'] else [])))
    if avatar or item['kind'] == 'channel' or (item['target'].get('browse_id') or '').startswith('UC'):
        li.setProperty('round', '1')
    elif item['kind'] == 'playlist':
        # A Mix plays at once where a playlist opens its page (the window tells them apart the same way).
        playlist_id = item['target'].get('playlist_id') or (item['target'].get('browse_id') or '')[2:] or item.get('id')
        li.setProperty('badge', kodi.string(30306 if router.is_mix(playlist_id) else 30169))
        li.setProperty('badge_color', BADGE_COLOR)
    return li


def action_tile(item):
    """A thing to do rather than a page (New search, Clear search history): an icon on a plain tile."""
    li = xbmcgui.ListItem(item['title'], offscreen=True)
    art = {'icon': icon(item['icon'])}
    if item.get('fanart'):  # the picture behind the details, as on the tiles around it
        art['fanart'] = item['fanart']
    relay.set_art(li, art)
    li.setProperty('icon_tile', '1')
    li.setProperty('plot', item.get('plot', ''))
    return li


def query_tile(item):
    """A past search, its words written large on the tile."""
    li = xbmcgui.ListItem(item['title'], offscreen=True)
    li.setProperty('text_tile', '1')
    li.setProperty('plot', item.get('plot', ''))
    return li


def comment_tile(item):
    """A comment: its author's picture and the start of its text on the tile, the author and the likes, age
    and replies below it. The details panel shows the whole text, which scrolls when long, over the video's
    picture."""
    comment = item['comment']
    li = xbmcgui.ListItem(comment['author'], offscreen=True)
    details = ' • '.join(router.comment_details(comment))
    li.setLabel2(details)
    relay.set_art(li, {'icon': comment['thumb'] or icon('account'), 'fanart': item.get('fanart') or ''})
    li.setProperty('comment_tile', '1')
    li.setProperty('text', ' '.join(comment['text'].split()))
    li.setProperty('plot', '\n'.join(line for line in (details, comment['text']) if line))
    return li


def tile(item, known, threshold, avatar=False, fanart=''):
    if item['kind'] == 'comment':
        return comment_tile(item)
    if item['kind'] == 'video':
        return video_tile(item, known, threshold, fanart)
    if item['kind'] == 'action':
        return action_tile(item)
    if item['kind'] == 'query':
        return query_tile(item)
    return folder_tile(item, avatar, fanart)
