# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Clips (youtube.com/clip/<id>): a few seconds to a minute of a video. The plugin plays the video from the clip's
start (see router.Plugin.clip) and asks the service, through END_PROPERTY, to stop it at the clip's end. Seeking
past the end or back before the start plays on: it only stops on reaching the end."""
import json
import threading

import xbmc
import xbmcgui

END_PROPERTY = 'plugin.video.youtube.clip_end'
POLL = 0.25  # seconds between readings of the time played


def request_end(video_id, seconds):
    """From the plugin: stop this video at `seconds` once it plays."""
    xbmcgui.Window(10000).setProperty(END_PROPERTY, json.dumps({'v': video_id, 'end': seconds}))


class ClipEnd(xbmc.Player):
    """Lives in the service; stops a clip's video at the clip's end."""

    def __init__(self):
        xbmc.Player.__init__(self)
        self.playing = None

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        self.playing = None
        window = xbmcgui.Window(10000)
        raw = window.getProperty(END_PROPERTY)
        if not raw:
            return
        window.clearProperty(END_PROPERTY)
        wanted = json.loads(raw)
        try:
            if wanted['v'] not in self.getPlayingFile():
                return
        except RuntimeError:
            return
        self.playing = wanted
        thread = threading.Thread(target=self._watch, args=(wanted,), name='youtube-clip-end')
        thread.daemon = True
        thread.start()

    def onPlayBackStopped(self):  # noqa: N802
        self.playing = None

    def onPlayBackEnded(self):  # noqa: N802
        self.playing = None

    def _watch(self, wanted):
        monitor = xbmc.Monitor()
        while self.playing is wanted and not monitor.waitForAbort(POLL):
            if self.reached(wanted['end']):
                self.playing = None
                self.stop()

    def reached(self, end):
        """Whether playback has got to `end`."""
        try:
            return self.getTime() >= end
        except RuntimeError:
            return False
