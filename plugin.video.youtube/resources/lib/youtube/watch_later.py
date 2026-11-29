# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Remove from Watch later after watching: once a video the plugin started stops past the watched threshold,
the service takes it off the signed-in account's Watch later playlist, as earlier versions of the add-on did.
It does so quietly; a video that wasn't in Watch later is left as it was."""
import threading

from . import http, innertube, kodi, pages


def enabled():
    return kodi.setting_bool('watch_later_autoremove')


def wanted(percent):
    """Whether to take the video off now that it stopped: turned on, signed in and watched far enough."""
    return enabled() and percent >= pages.watched_threshold() and innertube.InnerTube.signed_in()


def remove(video_id, api=None):
    api = api or innertube.InnerTube(priority=http.BACKGROUND)
    try:
        api.remove_from_playlist(innertube.WATCH_LATER, video_id)
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log_error('could not remove %s from Watch later: %s' % (video_id, exc))
        return
    kodi.log('removed %s from Watch later' % video_id)
    kodi.Cache.prune(0)  # a cached Watch later page would still list it


def after_playback(video_id, percent):
    """Called by the service when a video the plugin started stops, with how much of it was watched.
    Removes it in its own thread, so the player callbacks aren't held up by the request."""
    if wanted(percent):
        threading.Thread(target=remove, args=(video_id,), name='youtube-watch-later', daemon=True).start()
