# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Show a video's related videos once it plays to the end: an option, off by default. Only playing to the end
counts, not stopping, and only when nothing plays after it (a playlist's next video, or one picked meanwhile).

The TV interface shows them in its own window, as its Related videos menu entry does; it says it is open with
TV_PROPERTY, and the service leaves those videos to it. Any other video the plugin played shows them as the
plugin's Related videos listing: in place when a listing of the plugin is on screen, else in the Videos window."""
import threading
import urllib.parse

import xbmc
import xbmcgui

from . import kodi

TV_PROPERTY = 'youtube.tv_open'
QUIET_SECONDS = 3  # nothing may play for this long after the video ends
QUIET_STEP = 0.5


def wanted():
    return kodi.setting_bool('related_after_playback')


def nothing_follows(monitor=None, player=None):
    """Whether Kodi plays nothing for QUIET_SECONDS. False as soon as something plays, or Kodi is shutting down."""
    monitor = monitor or xbmc.Monitor()
    player = player or xbmc.Player()
    for _ in range(int(QUIET_SECONDS / QUIET_STEP)):
        if player.isPlaying() or monitor.waitForAbort(QUIET_STEP):
            return False
    return not player.isPlaying()


def tv_open():
    return bool(xbmcgui.Window(10000).getProperty(TV_PROPERTY))


def set_tv_open(is_open):
    """From the TV interface, as its window opens and closes."""
    window = xbmcgui.Window(10000)
    if is_open:
        window.setProperty(TV_PROPERTY, '1')
    else:
        window.clearProperty(TV_PROPERTY)


def listing_url(video_id):
    """The plugin's Related videos listing (router.url_for('related', v=...); the service doesn't load the router)."""
    return 'plugin://%s/related/?%s' % (kodi.ADDON_ID, urllib.parse.urlencode({'v': video_id}))


def after_ending(video_id):
    """Called by the service when a video the plugin played plays to the end. Waits in its own thread, so the
    player callbacks aren't held up."""
    if wanted() and not tv_open():
        threading.Thread(target=show_when_quiet, args=(video_id,), name='youtube-related', daemon=True).start()


def show_when_quiet(video_id):
    if nothing_follows() and not tv_open():
        show(video_id)


def show(video_id):
    """Open the plugin's Related videos listing: in place of a listing of the plugin on screen, so Back returns
    to it, else in the Videos window."""
    url = listing_url(video_id)
    in_plugin = (xbmc.getCondVisibility('Window.IsMedia')
                 and xbmc.getInfoLabel('Container.FolderPath').startswith('plugin://%s/' % kodi.ADDON_ID))
    kodi.log('showing related videos of %s' % video_id)
    xbmc.executebuiltin('Container.Update(%s)' % url if in_plugin else 'ActivateWindow(Videos,%s,return)' % url)
