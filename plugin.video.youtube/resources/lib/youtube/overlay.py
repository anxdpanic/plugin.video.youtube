# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The player overlay: the playing video in a box, with its comments or related videos beside it, so they can be
read without stopping it. A comment with replies opens them (Back goes back to the comments), any other shows its
whole text; picking a related video plays it; Show more adds the next page. Back leaves it, to full screen when
it was opened from there.

Kodi only draws a video in a window's videowindow control while the full screen video window isn't the one
showing (a dialog over it leaves the video full screen), so the overlay is a window of its own.

The service names the add-on's playing video in a Home window property (VIDEO_PROPERTY) while it plays, and
the signed-in account's rating of it (LIKE_PROPERTY: LIKE, DISLIKE or INDIFFERENT, once read), for skins to
show their own buttons by, and for the overlay routes, which keymaps and skins can run:
RunPlugin(plugin://plugin.video.youtube/overlay/comments/) and .../overlay/related/. The overlay_button setting
maps a remote button in full screen video to the first (see keymap_xml).

Its layout is the template resources/tv/youtube-overlay.xml, made for the current skin's fonts (see tv/skin.py)
before it opens. A skin can lay it out its own way with a youtube-overlay.xml of its own."""
import json
import os
import threading

import xbmc
import xbmcgui
import xbmcvfs

from . import http, kodi, seekpreview
from .innertube import InnerTubeError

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
LIVE_PROPERTY = 'plugin.video.youtube.live'
LIKE_PROPERTY = 'plugin.video.youtube.like_status'  # see rating.publish
# The playing video's facts (see router.fact_properties), each as a Home window property named after it:
# plugin.video.youtube.views and so on. Kodi has no infolabel for the playing item's own properties.
FACTS = ('subscribers', 'views', 'likes', 'published', 'upload_date')
FACT_PROPERTY = 'plugin.video.youtube.%s'
COMMENTS, RELATED, REPLIES, CHAT = 'comments', 'related', 'replies', 'chat'
NEWEST_COMMENTS = 'comments_newest'  # the comments, newest first: the order button's other order
TAB_BUTTONS = {COMMENTS: 101, RELATED: 102, CHAT: 104}
ORDER_BUTTON = 103
LIST = 50
CHAT_LIST = 51  # a live stream's chat: shorter rows than the other lists'
CHAT_KEEP = 200  # messages the chat list holds; older ones go
CHAT_RETRY = 10  # seconds before a chat read that failed is tried again
CLOSE_ACTIONS = (9, 10, 92)  # parent dir, previous menu, back
FOCUS_STEP = 10  # ms between looks at whether a control to focus shows yet
FOCUS_TRIES = 50  # how many looks before it's focused anyway (half a second)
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


def playing_live():
    """Whether the add-on's video playing now is a live stream (it then has a Live chat tab)."""
    return bool(xbmcgui.Window(10000).getProperty(LIVE_PROPERTY))


def expect(video_id, path, live=False, preview=None, facts=None):
    """From the plugin, as it hands Kodi a video's streams: name the video once it plays from `path`. `preview` is
    its storyboard for seek previews (see seekpreview.board), when it has one; `facts` its facts for skins (see
    FACTS)."""
    pending = {'v': video_id, 'path': path, 'live': live}
    if preview:
        pending['preview'] = preview
    if facts:
        pending['facts'] = facts
    xbmcgui.Window(10000).setProperty(PENDING_PROPERTY, json.dumps(pending))


def _forget_playing():
    window = xbmcgui.Window(10000)
    window.clearProperty(VIDEO_PROPERTY)
    window.clearProperty(LIVE_PROPERTY)
    window.clearProperty(LIKE_PROPERTY)
    _publish_facts(window, {})


def _publish_facts(window, facts):
    """Set the playing video's facts (see FACTS) as Home window properties, clearing those it hasn't got."""
    for name in FACTS:
        if facts.get(name):
            window.setProperty(FACT_PROPERTY % name, facts[name])
        else:
            window.clearProperty(FACT_PROPERTY % name)


class NowPlaying(xbmc.Player):
    """Lives in the service; keeps VIDEO_PROPERTY naming the add-on's video while it plays, and LIVE_PROPERTY set
    while that is a live stream. `started(video_id)` is called once a video of the add-on's plays (the service
    reads its rating there, see rating.publish_current)."""

    def __init__(self, started=None):
        xbmc.Player.__init__(self)
        self.started = started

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
            new = window.getProperty(VIDEO_PROPERTY) != wanted['v']  # not the same video's streams starting again
            window.setProperty(VIDEO_PROPERTY, wanted['v'])
            window.setProperty(LIVE_PROPERTY, '1' if wanted.get('live') else '')
            _publish_facts(window, wanted.get('facts') or {})
            if new:
                window.clearProperty(LIKE_PROPERTY)
                if self.started:
                    self.started(wanted['v'])
                if wanted.get('preview'):  # seek previews while this video plays (already followed if not new)
                    seekpreview.follow(wanted['preview'], lambda video_id=wanted['v']: playing_video() == video_id)
        else:
            _forget_playing()  # something else plays

    def onPlayBackStopped(self):  # noqa: N802
        _forget_playing()

    def onPlayBackEnded(self):  # noqa: N802
        _forget_playing()

    def onPlayBackError(self):  # noqa: N802
        _forget_playing()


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


class ChatFeed(threading.Thread):
    """Reads a live stream's chat until stopped or it ends: `load(token)` returns (ListItems, the token for the next
    read or None, seconds to wait for it), the first read without a token; `add(items)` gets each read's."""

    def __init__(self, load, add):
        threading.Thread.__init__(self, name='youtube-live-chat', daemon=True)
        self.load = load
        self.add = add
        self.token = None
        self.done = threading.Event()

    def read(self):
        """One read; the seconds to wait for the next, 0 when the chat has ended."""
        items, self.token, wait = self.load(self.token)
        self.add(items)
        return wait if self.token else 0

    def run(self):
        while not self.done.is_set():
            try:
                wait = self.read()
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('live chat: %s' % exc)
                wait = CHAT_RETRY  # a read that failed is tried again
            if not wait:
                break
            self.done.wait(wait)

    def stop(self):
        self.done.set()


class OverlayWindow(xbmcgui.WindowXML):
    """The overlay. `loaders` maps COMMENTS, RELATED and REPLIES to View loaders, NEWEST_COMMENTS for the comments
    newest first when that order can be chosen, and CHAT for a live stream's chat (see ChatFeed): a comment's
    replies take its replies_token as their first token. Items say what they are in the property kind (comment,
    video, more, chat, notice); a comment carries author and text, and replies_token when it has replies; a video
    carries video_id; a chat message author and text. After it closes, `chosen` is the video picked, or None."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args)
        self.loaders = kwargs['loaders']
        self.tab = kwargs['tab']
        self.roots = {}  # loader key -> its View, loaded once
        self.views = []  # the tab's View, then a comment's replies while they are listed
        self.newest = False  # the comments newest first rather than top first (see ORDER_BUTTON)
        self.chosen = None
        self.watcher = PlaybackEnd(lambda: self.close())  # closes it when playback stops or ends
        self.chat = None  # the ChatFeed, once the Live chat tab was shown
        self.chat_items = []  # the newest CHAT_KEEP messages
        self.chat_lock = threading.Lock()

    def onInit(self):  # noqa: N802 (Kodi API)
        self.setProperty('can_order', '1' if NEWEST_COMMENTS in self.loaders else '')
        self.setProperty('has_chat', '1' if CHAT in self.loaders else '')
        self.show_tab(self.tab)

    def show_tab(self, tab):
        self.tab = tab
        self.setProperty('tab', tab)
        if tab == CHAT:
            return self._show_chat()
        self._show_order()
        key = self._root_key()
        if key not in self.roots:
            self.roots[key] = View(self.loaders[key])
            self._loading(self.roots[key].first_page)
        self.views = [self.roots[key]]
        self.show_view()
        return None

    def _show_chat(self):
        """The Live chat tab: the messages so far, newest at the bottom, and more as they come (see _add_chat)."""
        self.setProperty('heading', '')
        with self.chat_lock:
            self._list_chat(len(self.chat_items) - 1)
        if self.chat is None:
            self.setProperty('busy', '1')
            self.chat = ChatFeed(self.loaders[CHAT], self._add_chat)
            self.chat.start()

    def _list_chat(self, selected):
        """List the chat's messages on `selected` (holding the chat lock)."""
        listing = self.getControl(CHAT_LIST)
        listing.reset()
        listing.addItems(self.chat_items)
        self.setProperty('empty', '' if self.chat_items else '1')
        if self.chat_items:
            listing.selectItem(max(0, min(selected, len(self.chat_items) - 1)))
            self._focus(CHAT_LIST)
        else:
            self._focus(TAB_BUTTONS[CHAT])

    def _add_chat(self, items):
        """From the ChatFeed: a read's messages. The list follows them while it's on its last message; otherwise
        it stays on the one it's on (fewer when the oldest go)."""
        with self.chat_lock:
            self.clearProperty('busy')
            if not items and self.chat_items:
                return
            before = len(self.chat_items)
            self.chat_items = (self.chat_items + items)[-CHAT_KEEP:]
            if self.tab != CHAT:
                return
            dropped = before + len(items) - len(self.chat_items)
            position = self.getControl(CHAT_LIST).getSelectedPosition()
            following = not before or position >= before - 1
            self._list_chat(len(self.chat_items) - 1 if following else position - dropped)

    def stop_chat(self):
        if self.chat:
            self.chat.stop()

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
            self._focus(LIST)
        else:
            self._focus(TAB_BUTTONS[self.tab])

    def _focus(self, control_id):
        """Move the focus to a control once Kodi shows it. The lists show by the tab property, which Kodi reads on its
        next frame, and focusing one in the same moment the property was set did nothing: after switching back to
        Live chat, nothing had the focus until its next read, some ten seconds later (#1742)."""
        for _ in range(FOCUS_TRIES):
            if xbmc.getCondVisibility('Control.IsVisible(%d)' % control_id):
                break
            xbmc.sleep(FOCUS_STEP)
        self.setFocusId(control_id)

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
        if control_id == CHAT_LIST:
            item = self.getControl(CHAT_LIST).getSelectedItem()
            if item and item.getProperty('kind') == 'chat':
                xbmcgui.Dialog().textviewer(item.getLabel(), item.getProperty('text'))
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
        if action_id in TAB_STEPS and self.getFocusId() in (LIST, CHAT_LIST):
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
    window.stop_chat()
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
