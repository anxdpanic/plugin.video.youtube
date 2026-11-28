# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Starting a video part way in, and playing it as audio or video whatever the Audio only setting says.

Kodi ignores StartOffset on an item a plugin resolves when the item it was asked to play didn't carry one
(a .strm file, a favourite, Player.Open), so the plugin leaves the start time here and the service seeks once
the video is playing.

Kodi keeps a resume point per play URL, so the way to play a video is passed beside the URL rather than in
it: played as audio or with video, it is the listed URL, and stopping either way resumes from there."""
import json

import xbmc
import xbmcgui

PROPERTY = 'youtube.start_at'
MODE_PROPERTY = 'youtube.play_mode'
TOLERANCE = 2.0  # seconds: already this close (StartOffset did work), so don't seek again


def request(video_id, seconds):
    """From the plugin: start this video at `seconds` once it plays."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return
    if seconds > 0:
        xbmcgui.Window(10000).setProperty(PROPERTY, json.dumps({'v': video_id, 't': seconds}))


def request_mode(video_id, mode):
    """From a menu: play this video's next start as 'audio' or 'video'."""
    xbmcgui.Window(10000).setProperty(MODE_PROPERTY, json.dumps({'v': video_id, 'mode': mode}))


def take_mode(video_id):
    """The way a menu asked to play this video ('audio' or 'video'), once; None when nothing asked."""
    window = xbmcgui.Window(10000)
    raw = window.getProperty(MODE_PROPERTY)
    if not raw:
        return None
    window.clearProperty(MODE_PROPERTY)
    wanted = json.loads(raw)
    return wanted['mode'] if wanted.get('v') == video_id else None


class StartAt(xbmc.Player):
    """Lives in the service; seeks a video the plugin asked to start part way in."""

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        window = xbmcgui.Window(10000)
        raw = window.getProperty(PROPERTY)
        if not raw:
            return
        window.clearProperty(PROPERTY)
        wanted = json.loads(raw)
        try:
            if wanted['v'] in self.getPlayingFile() and abs(self.getTime() - wanted['t']) > TOLERANCE:
                self.seekTime(wanted['t'])
        except RuntimeError:  # playback already ended
            pass
