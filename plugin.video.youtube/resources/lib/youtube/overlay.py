# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The player overlay: the playing video in a box, with its comments or related videos beside it, so they can be
read without stopping it. Back goes back to the full screen video; picking a related video plays it.

Kodi only draws a video in a window's videowindow control while the full screen video window isn't the one
showing (a dialog over it leaves the video full screen), so the overlay is a window of its own.

The service names the add-on's playing video in a Home window property (VIDEO_PROPERTY) while it plays, for
skins to show their own buttons by, and for the overlay routes, which keymaps and skins can run:
RunPlugin(plugin://plugin.video.youtube/overlay/comments/) and .../overlay/related/.

Its layout is resources/skins/Default/1080i/youtube-overlay.xml; a skin can replace it with a file of that name."""
import json

import xbmc
import xbmcgui

from . import kodi

XML = 'youtube-overlay.xml'
VIDEO_PROPERTY = 'plugin.video.youtube.video_id'
PENDING_PROPERTY = 'youtube.overlay_pending'
COMMENTS, RELATED = 'comments', 'related'
TAB_BUTTONS = {COMMENTS: 101, RELATED: 102}
LIST = 50
CLOSE_ACTIONS = (9, 10, 92)  # parent dir, previous menu, back


def playing_video():
    """The add-on's video playing now, or ''."""
    return xbmcgui.Window(10000).getProperty(VIDEO_PROPERTY)


def expect(video_id, path):
    """From the plugin, as it hands Kodi a video's streams: name the video once it plays from `path`."""
    xbmcgui.Window(10000).setProperty(PENDING_PROPERTY, json.dumps({'v': video_id, 'path': path}))


class NowPlaying(xbmc.Player):
    """Lives in the service; keeps VIDEO_PROPERTY naming the add-on's video while it plays."""

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        window = xbmcgui.Window(10000)
        raw = window.getProperty(PENDING_PROPERTY)
        try:
            playing = self.getPlayingFile()
        except RuntimeError:  # playback already ended
            return
        wanted = json.loads(raw) if raw else {}
        if wanted and (wanted['path'] == playing or wanted['v'] in playing):
            window.clearProperty(PENDING_PROPERTY)
            window.setProperty(VIDEO_PROPERTY, wanted['v'])
        else:
            window.clearProperty(VIDEO_PROPERTY)  # something else plays

    def onPlayBackStopped(self):  # noqa: N802
        xbmcgui.Window(10000).clearProperty(VIDEO_PROPERTY)

    def onPlayBackEnded(self):  # noqa: N802
        xbmcgui.Window(10000).clearProperty(VIDEO_PROPERTY)

    def onPlayBackError(self):  # noqa: N802
        xbmcgui.Window(10000).clearProperty(VIDEO_PROPERTY)


class OverlayWindow(xbmcgui.WindowXML):
    """The overlay. `loaders` maps each tab (COMMENTS, RELATED) to a function returning its ListItems; a related
    video's item carries its id in the property video_id. After it closes, `chosen` is the video picked, or None."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args)
        self.loaders = kwargs['loaders']
        self.tab = kwargs['tab']
        self.loaded = {}
        self.chosen = None

    def onInit(self):  # noqa: N802 (Kodi API)
        self.show_tab(self.tab)

    def show_tab(self, tab):
        """List the tab's items, loading them the first time."""
        self.tab = tab
        self.setProperty('tab', tab)
        if tab not in self.loaded:
            self.setProperty('busy', '1')
            self.loaded[tab] = self.loaders[tab]()
            self.clearProperty('busy')
        listing = self.getControl(LIST)
        listing.reset()
        listing.addItems(self.loaded[tab])
        self.setProperty('empty', '' if self.loaded[tab] else '1')
        self.setFocusId(LIST if self.loaded[tab] else TAB_BUTTONS[tab])

    def onClick(self, control_id):  # noqa: N802 (Kodi API)
        for tab, button in TAB_BUTTONS.items():
            if control_id == button:
                return self.show_tab(tab)
        if control_id == LIST:
            item = self.getControl(LIST).getSelectedItem()
            video_id = item.getProperty('video_id') if item else ''
            if video_id:
                self.chosen = video_id
                self.close()
        return None

    def onAction(self, action):  # noqa: N802 (Kodi API)
        if action.getId() in CLOSE_ACTIONS:
            self.close()


def show(loaders, tab):
    """Open the overlay on `tab` until Back; the video picked in it, or None. Back to the full screen video after."""
    window = OverlayWindow(XML, kodi.ADDON_PATH, 'Default', '1080i', loaders=loaders, tab=tab)
    window.doModal()
    chosen = window.chosen
    del window
    if not chosen and xbmc.Player().isPlayingVideo():
        xbmc.executebuiltin('ActivateWindow(fullscreenvideo)')
    return chosen
