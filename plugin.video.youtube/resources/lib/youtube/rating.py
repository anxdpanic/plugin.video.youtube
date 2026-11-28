# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Rate video after watching: when a video the plugin started stops, ask whether the viewer liked it.

Only for the signed-in account, only for a video that has no rating yet, and only for a single video unless
Rate videos in playlists is on too. The current rating and the like button's own parameters come from the
TV client's watch-next page; the rating is saved through the endpoints the TV app's like button uses."""
import threading

import xbmc
import xbmcgui

from . import http, innertube, kodi, parser

# (status sent, its label in the dialog, what the notification says once it's saved)
CHOICES = (('LIKE', 30245, 30247), ('DISLIKE', 30246, 30248))


def enabled():
    return kodi.setting_bool('rate_after_playback')


def wanted():
    """Whether to ask now that playback stopped: turned on, signed in, and a single video unless playlists
    are rated too (Kodi's video playlist holds the queue a playlist or the Shorts feed plays from)."""
    if not enabled() or not innertube.InnerTube.signed_in():
        return False
    return kodi.setting_bool('rate_playlists') or xbmc.PlayList(xbmc.PLAYLIST_VIDEO).size() < 2


def current(api, video_id):
    """The video's like button for the signed-in account (see parser.like_state), or None when it can't be
    read."""
    try:
        return parser.like_state(api.next(video_id))
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log('no rating for %s: %s' % (video_id, exc))
        return None


def choose():
    """The choice picked in the dialog, from CHOICES, or None when it was cancelled."""
    picked = xbmcgui.Dialog().select(kodi.string(30244), [kodi.string(label) for _, label, _ in CHOICES])
    return CHOICES[picked] if picked >= 0 else None


def save(api, video_id, status, params):
    """Send the rating; True when YouTube took it."""
    try:
        api.rate(video_id, status, params)
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log_error('could not rate %s: %s' % (video_id, exc))
        return False
    return True


def notify(string_id):
    xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(string_id),
                                  xbmcgui.NOTIFICATION_INFO, 2500, False)


def ask(video_id, api=None):
    """Ask for a rating when the video has none yet, and save the one picked."""
    api = api or innertube.InnerTube()
    state = current(api, video_id)
    if not state or state['status'] != 'INDIFFERENT':
        return
    choice = choose()
    if not choice:
        return
    status, _, done = choice
    notify(done if save(api, video_id, status, state.get(status)) else 30249)


def after_playback(video_id):
    """Called by the service when a video the plugin started stops. Asks in its own thread, so the player
    callbacks aren't held up by the request or the dialog."""
    if wanted():
        threading.Thread(target=ask, args=(video_id,), name='youtube-rating', daemon=True).start()
