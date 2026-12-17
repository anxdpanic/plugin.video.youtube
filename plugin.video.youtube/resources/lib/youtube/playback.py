# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Starting a video part way in, and playing it as audio or video whatever the Audio only setting says.

Kodi ignores StartOffset on an item a plugin resolves when the item it was asked to play didn't carry one
(a .strm file, a favourite, Player.Open), so the plugin leaves the start time here and the service seeks once
the video is playing. Likewise for resuming what a remote hands over: Kodi keeps a resume point for it, but
only resumes what the viewer picks in its lists.

Also showing full screen what the viewer picked. Kodi only does so for a playlist's first video, and still counts a
playlist started while an earlier one plays as past it, so that one would play behind the page it was picked on.

Kodi keeps a resume point per play URL, so the way to play a video is passed beside the URL rather than in
it: played as audio or with video, it is the listed URL, and stopping either way resumes from there."""
import json
import re
import time

import xbmc
import xbmcgui

from . import kodi

PROPERTY = 'youtube.start_at'
MODE_PROPERTY = 'youtube.play_mode'
FULLSCREEN_PROPERTY = 'youtube.fullscreen'
FULLSCREEN_WAIT = 120  # seconds the picked video has to start (it may ask for a quality first)
RESUME_WAIT = 120  # seconds a video to resume has to start, likewise
TOLERANCE = 2.0  # seconds: already this close (StartOffset did work), so don't seek again
SUBTITLES_SETTING = 'subs_auto'
OWN_MANIFEST = re.compile(r'/mpd/[A-Za-z0-9_-]{11}\.mpd')  # what the add-on's videos play from
# what Kodi was asked to play for one of them; inputstream.sabr plays a googlevideo address instead of the manifest
OWN_PLAY = re.compile(r'^plugin://plugin\.video\.youtube/play/?\?(?:.*&)?v=[A-Za-z0-9_-]{11}')


def _playing(player, video_id):
    """Whether `video_id` is what plays. The file playing names it when it's the add-on's manifest, but not when
    inputstream.sabr plays a googlevideo address (its id= is another id), so the item Kodi was asked to play
    counts too: the add-on's play URL, which carries v=."""
    return video_id in player.getPlayingFile() or \
        ('v=%s' % video_id) in xbmc.getInfoLabel('Player.Filenameandpath')


def request(video_id, seconds):
    """From the plugin: start this video at `seconds` once it plays."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return
    if seconds > 0:
        xbmcgui.Window(10000).setProperty(PROPERTY, json.dumps({'v': video_id, 't': seconds}))


def request_resume(path):
    """From the plugin: resume what Kodi was asked to play as `path` once it plays. Kodi keeps a resume point for
    a path however it was played, but starts at 0:00 unless asked to resume."""
    xbmcgui.Window(10000).setProperty(PROPERTY, json.dumps({'resume': path, 'until': time.time() + RESUME_WAIT}))


def forget():
    """From the plugin: what it plays starts where Kodi starts it, whatever was asked before."""
    xbmcgui.Window(10000).clearProperty(PROPERTY)


def _resume_point(player, path):
    """Kodi's resume point for what plays, in seconds: Kodi gives it to the item it plays, from its database.
    None when that item isn't `path` (a .strm file holding it has its own resume point, which Kodi offers
    itself) or when Kodi was asked for a time or a percentage to start at (Player.Open's resume option)."""
    item = player.getPlayingItem()
    asked = float(item.getProperty('StartOffset') or 0) > 0 or bool(item.getProperty('StartPercent'))
    if asked or item.getPath() != path:
        return None
    return item.getVideoInfoTag().getResumeTime() or None


def request_fullscreen(video_id):
    """From where the viewer picks a video: show it full screen once it plays."""
    xbmcgui.Window(10000).setProperty(FULLSCREEN_PROPERTY,
                                      json.dumps({'v': video_id, 'until': time.time() + FULLSCREEN_WAIT}))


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
    """Lives in the service; seeks a video the plugin asked to start part way in, or to resume."""

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        window = xbmcgui.Window(10000)
        raw = window.getProperty(PROPERTY)
        if not raw:
            return
        window.clearProperty(PROPERTY)
        wanted = json.loads(raw)
        try:
            if 'resume' in wanted:
                start = _resume_point(self, wanted['resume']) if time.time() <= wanted['until'] else None
            else:
                start = wanted['t'] if _playing(self, wanted['v']) else None
            if start and abs(self.getTime() - start) > TOLERANCE:
                self.seekTime(start)
        except RuntimeError:  # playback already ended
            pass


class Fullscreen(xbmc.Player):
    """Lives in the service; brings up the full screen video once the picked one plays. Only picking asks for
    it: a playlist moving on by itself leaves the viewer where they are."""

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        window = xbmcgui.Window(10000)
        raw = window.getProperty(FULLSCREEN_PROPERTY)
        if not raw:
            return
        wanted = json.loads(raw)
        if time.time() > wanted['until']:
            window.clearProperty(FULLSCREEN_PROPERTY)
            return
        try:
            if not _playing(self, wanted['v']):
                return  # e.g. the video being left starts its streams again
        except RuntimeError:  # playback already ended
            return
        window.clearProperty(FULLSCREEN_PROPERTY)
        if self.isPlayingVideo():
            xbmc.executebuiltin('ActivateWindow(fullscreenvideo)')


def _own_video(player):
    """Whether the video playing is one of the add-on's: played from its manifest, or through inputstream.sabr
    from its play URL."""
    return bool(OWN_MANIFEST.search(player.getPlayingFile())
                or OWN_PLAY.search(xbmc.getInfoLabel('Player.Filenameandpath')))


def subtitle_index(streams, language):
    """The subtitle stream to show: the first in `language` (Kodi names them in ISO 639-2, "eng"), else the
    first; None when there are none. The manifest lists a language's uploaded tracks before its auto-generated
    ones, so an uploaded one wins and an auto-generated one stands in when it's all there is."""
    if not streams:
        return None
    return next((index for index, stream in enumerate(streams) if stream == language), 0)


class SubtitlesOn(xbmc.Player):
    """Lives in the service; with Turn on subtitles automatically, shows the subtitles of the add-on's video once
    it plays (see _own_video), in Kodi's language when it has some (see subtitle_index)."""

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        if not kodi.setting_bool(SUBTITLES_SETTING):
            return
        try:
            if not self.isPlayingVideo() or not _own_video(self):
                return
            streams = self.getAvailableSubtitleStreams()
        except RuntimeError:  # playback already ended
            return
        index = subtitle_index(streams, xbmc.convertLanguage(kodi.language()[0], xbmc.ISO_639_2))
        if index is not None:
            self.setSubtitleStream(index)
            self.showSubtitles(True)
