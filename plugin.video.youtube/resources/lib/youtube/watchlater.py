# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Remove watched videos from Watch later: an option, as YouTube itself keeps them there until they are
taken off by hand. Videos played from the Watch later list (or its Play all) are removed once the service
sees them stop past the watched percentage or play to the end. With Also videos played from elsewhere on,
a watched video played from any other page is removed too, once Watch later is found to hold it."""
import threading

import xbmc

from . import http, innertube, kodi, pages, parser

WATCH_LATER_PAGE = 'VL' + innertube.WATCH_LATER
# How a video was played, as the plugin tells the service (history.publish): False when it isn't to be
# taken off, True when it was played from Watch later, CHECK when Watch later is to be looked up first.
CHECK = 'check'
MAX_PAGES = 10  # Watch later pages looked through for a video played from elsewhere


def wanted():
    return kodi.setting_bool('watch_later_remove_watched')


def anywhere():
    return wanted() and kodi.setting_bool('watch_later_remove_anywhere')


def tile_listed(item, page_id=None):
    """Whether a video tile is listed in Watch later: shown on its page, or, wherever it shows (its Next
    pages, the Library's Watch later row), a tile YouTube plays within Watch later or lets take off it."""
    in_list = ((item.get('target') or {}).get('playlist_id'), (item.get('playlist_entry') or {}).get('playlist_id'))
    return page_id == WATCH_LATER_PAGE or innertube.WATCH_LATER in in_list


def how(from_watch_later):
    """What the plugin tells the service about a video it plays (see CHECK)."""
    if not wanted():
        return False
    if from_watch_later:
        return True
    return CHECK if anywhere() else False


def after_watching(video_id, played=True):
    """Called by the service when a video it was told about (see how) stops watched. Removes it in its own
    thread, so the player callbacks aren't held up by the requests."""
    if not wanted():
        return
    target = remove_if_listed if played == CHECK else remove
    threading.Thread(target=target, args=(video_id,), name='youtube-watch-later', daemon=True).start()


def video_ids(fetch, max_pages=MAX_PAGES):
    """The video ids on Watch later's first `max_pages` pages, page by page (stops early when the caller
    has found what it is looking for). `fetch` is pages.Pages.fetch, so a page just listed is re-used."""
    page = parser.parse_page(fetch({'ep': 'browse', 'id': WATCH_LATER_PAGE}))
    shelves = [s for s in page['shelves'] if s['items']]
    items, token = [i for s in shelves for i in s['items']], pages.paged_token(shelves, page)
    for number in range(1, max_pages + 1):
        yield {i['target'].get('video_id') or i.get('id') for i in items if i['kind'] == 'video'}
        if not token or number == max_pages:
            return
        items, next_token = pages.list_batch(parser.parse_page(fetch({'ep': 'browse', 'ctoken': token})))
        token = next_token if next_token != token else None


def listed(video_id, api=None):
    """Whether Watch later holds the video, as far as its first MAX_PAGES pages show."""
    fetch = pages.Pages(api or innertube.InnerTube(priority=http.BACKGROUND)).fetch
    try:
        return any(video_id in ids for ids in video_ids(fetch))
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log_error('could not look up Watch later for %s: %s' % (video_id, exc))
        return False


def remove_if_listed(video_id):
    if listed(video_id):
        remove(video_id)
    else:
        kodi.log('watched %s is not in Watch later' % video_id)


def remove(video_id):
    try:
        innertube.InnerTube(priority=http.BACKGROUND).remove_from_playlist(innertube.WATCH_LATER, video_id)
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log_error('could not remove %s from Watch later: %s' % (video_id, exc))
        return
    kodi.log('removed watched %s from Watch later' % video_id)
    kodi.Cache.prune(0)  # a cached Watch later page would still list it
    if WATCH_LATER_PAGE in xbmc.getInfoLabel('Container.FolderPath'):
        xbmc.executebuiltin('Container.Refresh')
