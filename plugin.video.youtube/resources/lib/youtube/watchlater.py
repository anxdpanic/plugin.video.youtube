# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Remove watched videos from Watch later: an option, as YouTube itself keeps them there until they are
taken off by hand. Only videos played from the Watch later list (or its Play all) are removed, once the
service sees them stop past the watched percentage or play to the end."""
import threading

import xbmc

from . import http, innertube, kodi

WATCH_LATER_PAGE = 'VL' + innertube.WATCH_LATER


def wanted():
    return kodi.setting_bool('watch_later_remove_watched')


def after_watching(video_id):
    """Called by the service when a video played from Watch later stops watched. Removes it in its own
    thread, so the player callbacks aren't held up by the request."""
    if wanted():
        threading.Thread(target=remove, args=(video_id,), name='youtube-watch-later', daemon=True).start()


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
