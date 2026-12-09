# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The player overlay: the playing video in a box, with its comments or related videos beside it, so they can be
read without stopping it. A comment with replies opens them (Back goes back to the comments), any other shows its
whole text; picking a related video plays it; Show more adds the next page. Back leaves it, to full screen when
it was opened from there.

Kodi only draws a video in a window's videowindow control while the full screen video window isn't the one
showing (a dialog over it leaves the video full screen), so the overlay is a window of its own.

The service names the add-on's playing video in a Home window property (VIDEO_PROPERTY) while it plays, for
skins to show their own buttons by, and for the overlay routes, which keymaps and skins can run:
RunPlugin(plugin://plugin.video.youtube/overlay/comments/) and .../overlay/related/. The overlay_button setting
maps a remote button in full screen video to the first (see keymap_xml).

Its layout is the template resources/tv/youtube-overlay.xml, made for the current skin's fonts (see tv/skin.py)
before it opens. A skin can lay it out its own way with a youtube-overlay.xml of its own."""
import json
import os

import xbmc
import xbmcgui
import xbmcvfs

from . import kodi

XML = 'youtube-overlay.xml'
TEMPLATE = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', XML)
WINDOW_DIR = os.path.join(kodi.TEMP_DIR, 'overlay')
# role -> (size at 1080 lines, bold), as tv/skin.py picks the skin's fonts by
ROLES = {
    'title': (30, True),
    'meta': (30, False),
    'tab': (30, False),
    'item_title': (30, True),
    'item_meta': (27, False),
    'item_text': (27, False),
}
VIDEO_PROPERTY = 'plugin.video.youtube.video_id'
PENDING_PROPERTY = 'youtube.overlay_pending'
COMMENTS, RELATED, REPLIES = 'comments', 'related', 'replies'
NEWEST_COMMENTS = 'comments_newest'  # the comments, newest first: the order button's other order
TAB_BUTTONS = {COMMENTS: 101, RELATED: 102}
ORDER_BUTTON = 103
LIST = 50
CLOSE_ACTIONS = (9, 10, 92)  # parent dir, previous menu, back
TAB_STEPS = {1: -1, 2: 1}  # Left and Right in the list: the tab before or after
# The overlay_button setting: which remote button opens the overlay in full screen video.
KEYMAP_SETTING = 'overlay_button'
KEYMAP_FILE = 'special://profile/keymaps/plugin.video.youtube.overlay.xml'
BUTTONS = {
    1: (('keyboard', 'i'), ('remote', 'info')),
    2: (('keyboard', 'c'), ('remote', 'title')),  # the context menu button
    3: (('remote', 'red'),),
    4: (('remote', 'green'),),
    5: (('remote', 'yellow'),),
    6: (('remote', 'blue'),),
}
OPEN_COMMAND = 'RunPlugin(plugin://%s/overlay/comments/)' % kodi.ADDON_ID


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


def more_item():
    """Show more, at the end of a list YouTube has more of."""
    li = xbmcgui.ListItem(kodi.string(30347), offscreen=True)
    li.setProperty('kind', 'more')
    return li


class View:
    """One list the overlay shows: a tab's, or a comment's replies. `load(token)` returns (ListItems, the token for
    the next page or None); token None is the first page."""

    def __init__(self, load, heading=''):
        self.load = load
        self.heading = heading
        self.items = []
        self.token = None
        self.position = 0

    def first_page(self):
        self.items, self.token = self.load(None)

    def next_page(self):
        more, self.token = self.load(self.token)
        self.items = self.items + more

    def listed(self):
        """The items to list: the loaded ones, and Show more while there are more."""
        return self.items + ([more_item()] if self.token else [])


class PlaybackEnd(xbmc.Player):
    """Calls `ended` when playback stops, ends or fails: the overlay then has no video left to sit beside."""

    def __init__(self, ended):
        xbmc.Player.__init__(self)
        self.ended = ended

    def onPlayBackStopped(self):  # noqa: N802 (Kodi API)
        self.ended()

    def onPlayBackEnded(self):  # noqa: N802
        self.ended()

    def onPlayBackError(self):  # noqa: N802
        self.ended()


class OverlayWindow(xbmcgui.WindowXML):
    """The overlay. `loaders` maps COMMENTS, RELATED and REPLIES to View loaders, and NEWEST_COMMENTS for the
    comments newest first when that order can be chosen: a comment's replies take its replies_token as their first
    token. Items say what they are in the property kind (comment, video, more); a
    comment carries author and text, and replies_token when it has replies; a video carries video_id. After it
    closes, `chosen` is the video picked, or None."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args)
        self.loaders = kwargs['loaders']
        self.tab = kwargs['tab']
        self.roots = {}  # loader key -> its View, loaded once
        self.views = []  # the tab's View, then a comment's replies while they are listed
        self.newest = False  # the comments newest first rather than top first (see ORDER_BUTTON)
        self.chosen = None
        self.watcher = PlaybackEnd(lambda: self.close())  # closes it when playback stops or ends

    def onInit(self):  # noqa: N802 (Kodi API)
        self.setProperty('can_order', '1' if NEWEST_COMMENTS in self.loaders else '')
        self.show_tab(self.tab)

    def show_tab(self, tab):
        self.tab = tab
        self.setProperty('tab', tab)
        self._show_order()
        key = self._root_key()
        if key not in self.roots:
            self.roots[key] = View(self.loaders[key])
            self._loading(self.roots[key].first_page)
        self.views = [self.roots[key]]
        self.show_view()

    def _root_key(self):
        """The loader for the tab shown: the comments' newest first ones when that order is chosen."""
        return NEWEST_COMMENTS if self.tab == COMMENTS and self.newest else self.tab

    def _show_order(self):
        """The order button's label: the order it switches to."""
        self.setProperty('order', kodi.string(30312 if self.newest else 30313))

    def show_view(self):
        """List the current view's items, back on the one it was left on."""
        view = self.views[-1]
        listing = self.getControl(LIST)
        listing.reset()
        listing.addItems(view.listed())
        self.setProperty('heading', view.heading)
        self.setProperty('empty', '' if view.items else '1')
        if view.items:
            listing.selectItem(min(view.position, len(view.items) - 1))
            self.setFocusId(LIST)
        else:
            self.setFocusId(TAB_BUTTONS[self.tab])

    def _loading(self, load):
        self.setProperty('busy', '1')
        try:
            load()
        finally:
            self.clearProperty('busy')

    def onClick(self, control_id):  # noqa: N802 (Kodi API)
        for tab, button in TAB_BUTTONS.items():
            if control_id == button:
                return self.show_tab(tab)
        if control_id == ORDER_BUTTON:
            self.newest = not self.newest
            return self.show_tab(COMMENTS)
        if control_id == LIST:
            listing = self.getControl(LIST)
            item = listing.getSelectedItem()
            if item:
                self.views[-1].position = listing.getSelectedPosition()
                self._choose(item)
        return None

    def _choose(self, item):
        kind = item.getProperty('kind')
        if kind == 'more':
            self._loading(self.views[-1].next_page)
            self.show_view()
        elif kind == 'video':
            self.chosen = item.getProperty('video_id')
            self.close()
        elif kind == 'comment' and item.getProperty('replies_token'):
            self._open_replies(item)
        elif kind == 'comment':
            xbmcgui.Dialog().textviewer(item.getProperty('author'), item.getProperty('text'))

    def _open_replies(self, comment):
        token = comment.getProperty('replies_token')
        view = View(lambda next_token: self.loaders[REPLIES](next_token or token),
                    kodi.formatted(30348, comment.getProperty('author')))
        self._loading(view.first_page)
        self.views.append(view)
        self.show_view()

    def onAction(self, action):  # noqa: N802 (Kodi API)
        action_id = action.getId()
        if action_id in TAB_STEPS and self.getFocusId() == LIST:
            self._step_tab(TAB_STEPS[action_id])
        elif action_id in CLOSE_ACTIONS:
            self._back()

    def tabs(self):
        """The tabs this overlay has, in order."""
        return [tab for tab in TAB_BUTTONS if tab in self.loaders]

    def _step_tab(self, step):
        """The tab before (-1) or after (1) the one shown; none past the first or last."""
        tabs = self.tabs()
        index = tabs.index(self.tab) + step
        if 0 <= index < len(tabs):
            self.show_tab(tabs[index])

    def _back(self):
        if len(self.views) > 1:  # back from a comment's replies to the comments
            self.views.pop()
            self.show_view()
        else:
            self.close()


def prepare():
    """Write the overlay's window for the current skin's fonts; returns the folder to open it from."""
    from .tv import skin
    return skin.write_window(TEMPLATE, XML, WINDOW_DIR, skin.current_fonts(ROLES))


def show(loaders, tab):
    """Open the overlay on `tab` until Back; the video picked in it, or None. Back to the full screen video after,
    when it was opened from there."""
    from_fullscreen = xbmc.getCondVisibility('Window.IsActive(fullscreenvideo)')
    window = OverlayWindow(XML, prepare(), 'Default', '1080i', loaders=loaders, tab=tab)
    window.doModal()
    chosen = window.chosen
    del window
    if not chosen and from_fullscreen and xbmc.Player().isPlayingVideo():
        xbmc.executebuiltin('ActivateWindow(fullscreenvideo)')
    return chosen


def keymap_xml(choice):
    """The keymap that opens the overlay with the button the overlay_button setting names, or None for none."""
    buttons = BUTTONS.get(choice)
    if not buttons:
        return None
    devices = {}
    for device, key in buttons:
        devices.setdefault(device, []).append('<%s>%s</%s>' % (key, OPEN_COMMAND, key))
    body = ''.join('<%s>%s</%s>' % (device, ''.join(keys), device) for device, keys in devices.items())
    return '<keymap><FullscreenVideo>%s</FullscreenVideo></keymap>\n' % body


def apply_keymap():
    """From the service, at start and when settings change: write, change or remove the overlay's keymap as the
    overlay_button setting says, and have Kodi read its keymaps again when it did."""
    path = xbmcvfs.translatePath(KEYMAP_FILE)
    wanted = keymap_xml(kodi.setting_int(KEYMAP_SETTING))
    current = None
    if os.path.exists(path):
        with open(path, encoding='utf-8') as handle:
            current = handle.read()
    if wanted == current:
        return
    if wanted:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(wanted)
    else:
        os.remove(path)
    xbmc.executebuiltin('Action(reloadkeymaps)')
