# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV interface's window: a navigation rail, the focused video's details, and rows of tiles.

Kodi can't add rows to a window as it runs, so the window has two row lists: the focused row and a peek at the
next. Moving up or down fills them with other rows of the screen; each row keeps its tiles and the tile it
was on, so coming back to a row is instant."""
import threading
import traceback

import xbmc
import xbmcgui

from .. import (
    allsubs,
    art,
    auth,
    comments,
    describe,
    descriptions,
    favourites,
    http,
    kodi,
    localfeed,
    localfeeds,
    localsubs,
    maintenance,
    pages,
    parser,
    playback,
    related,
    relay,
    router,
    watchlater,
)
from ..innertube import WATCH_LATER, InnerTubeError
from . import items, model, skin

RAIL = 100
ROWS = (200, 201)
MORE_AT = 6  # load more of a row once the focus is this close to its end
PLAY_WAIT = 60  # seconds to wait for a chosen video to start before giving up on following it
PLAY_POLL = 2  # seconds between readings of the playback position
ENDED_WAIT = 2  # seconds Kodi has, once the player stops, to say playback ended
# Pages that list the watch history: built again once a video stops, so it goes to the front of History.
HISTORY_PAGES = ('FEhistory', 'FElibrary', 'FEmy_youtube')
HISTORY_WAIT = 3  # seconds YouTube has, once a video stops, to take the service's last report of it
ENDED_STEP = 0.25
PLOT_SCROLL = 'plot.scroll'  # set while the description may scroll (see _restart_plot_scroll)
PLOT_SETTLE = 0.3  # seconds the description's scrolling stays off after a move

ACTION_LEFT, ACTION_RIGHT, ACTION_UP, ACTION_DOWN = 1, 2, 3, 4
ACTION_BACK = (9, 10, 92)  # parent dir, previous menu, back
ACTION_CONTEXT = (11, 117)  # info, context menu
KEY_HOME = 61622  # browser_home, a remote's Home key: a button code, as the action is the keymap's
# The tv_home_key setting: whether the Home key goes to YouTube's home before Kodi's.
HOME_SETTING = 'tv_home_key'
HOME_POLL = 0.2  # seconds between looks at which window is in front, while a video plays
KODI_HOME = 10000
PLAYBACK_WINDOWS = (12005, 12006)  # full screen video, visualisation
LOCAL_FEED_TILES = 100  # videos the TV interface's New uploads (the local subscriptions' feed) shows


def resume_label(position):
    """Kodi's "Resume from ..." label. Kodi 19 and later word it with "{0:s}", older builds with "%s"."""
    label = xbmc.getLocalizedString(12022)
    return label.replace('{0:s}', position).replace('%s', position)


def _accounts_entries():
    """The rail's Accounts entry, named after the active account, unless "Show Accounts in the main menu" is off."""
    if not kodi.setting_bool('show_accounts'):
        return []
    account = auth.active_account()[1]
    return [{'id': 'accounts', 'title': (account or {}).get('name') or kodi.string(30108),
             'target': {'type': 'accounts'}, 'thumb': '', 'art': items.icon('account')}]


class PlayerWatcher(xbmc.Player):
    """Tells the window when playback starts or stops, so the rail's Now playing entry follows it."""

    def __init__(self, changed):
        xbmc.Player.__init__(self)
        self.changed = changed
        self.ends = 0  # times playback played to the end, for related videos after a video (see related)

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        self.changed()

    def onPlayBackStopped(self):  # noqa: N802
        self.changed()

    def onPlayBackEnded(self):  # noqa: N802
        self.ends += 1
        self.changed()

    def onPlayBackError(self):  # noqa: N802
        self.changed()


class TVWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.now_playing = False  # one of the add-on's videos plays: the rail starts with an entry for it
        self.rail_ids = []  # the entries the rail shows, in order
        self._rail_filled = False  # this window filled its rail (see _skin_reloaded)
        self.watcher = PlayerWatcher(self._show_now_playing)
        self.pages = pages.Pages()
        self.descriptions = descriptions.Descriptions()
        self.banners = art.Banners()
        self._banner_lock = threading.Lock()  # one banner lookup at a time: they share the store
        self._bannered = set()  # tiles (video or channel id) given their channel's banner, or whose channel has none
        self.threshold = pages.watched_threshold()
        self.entries = []
        self.stack = []
        self.top = 0
        self.current_entry = None
        self._described = set()
        self.watched = {}  # video id -> percent watched, for videos played from this window
        self._plot_timer = None
        self._home_watch = None  # the thread of _watch_for_home
        self.columns = skin.DEFAULT_COLUMNS  # the tile count it was laid out for
        self.handover = None  # where it was, when it closed to be laid out again
        self._focus = None  # laid out again: the control that had focus in the window it replaces

    # What a window laid out again takes over from the one it replaces.
    HANDED_OVER = ('entries', 'stack', 'top', 'current_entry', 'rail_ids', 'watched', '_described', '_bannered',
                   '_focus')

    def adopt(self, state):
        for name, value in state.items():
            setattr(self, name, value)

    def _columns_changed(self):
        kodi.refresh()  # an Addon object goes on answering with the settings it first read
        return skin.columns_setting() != self.columns

    def _lay_out_again(self):
        """Close, for open_window to open it again with the tile count now set, on the same screen and tile."""
        row = self._row(0)
        if row:
            try:
                row.pos = self.getControl(ROWS[0]).getSelectedPosition()
            except RuntimeError:
                pass
        self._hand_over()

    def _skin_reloaded(self):
        """Whether Kodi reloaded the skin (ReloadSkin, or a skin update) while the window was open. Kodi then builds
        the window's controls anew, but getControl goes on handing back the Python objects of the old ones, and
        using those crashes Kodi or reads stale values (#1689). Seen from the lists: this window filled its rail, yet
        Kodi reports it empty. Back from playback or a dialog, it still holds its entries. A window opened again
        (laid out again, or after a reload) hasn't filled its own yet, so it doesn't count."""
        # Home in front leaves the list empty too, so look whether the window is still in front after reading it.
        return (self._rail_filled and xbmc.getInfoLabel('Container(%d).NumItems' % RAIL) in ('', '0') and
                xbmc.getCondVisibility('Window.IsActive(%s)' % skin.XML_NAME))

    def _reopen_after_skin_reload(self):
        """Close, for open_window to open a new window (with live controls) on the same screen, touching none of
        this one's controls."""
        kodi.log('TV interface: the skin was reloaded, opening the window again')
        self._hand_over()

    def _hand_over(self):
        """Close with what a new window takes over (see HANDED_OVER), for open_window to open it on the same screen."""
        if self.stack:
            self.stack[-1].top = self.top
        if self._plot_timer:
            self._plot_timer.cancel()
        try:
            self._focus = self.getFocusId()
        except RuntimeError:  # nothing has focus while the window comes back
            self._focus = ROWS[0]
        self.handover = {name: getattr(self, name) for name in self.HANDED_OVER}
        self.close()

    def onInit(self):  # noqa: N802 (Kodi API)
        try:
            self._init()
        except Exception:
            # Kodi only prints a callback's error when debug logging is on; keep it in the log either way.
            kodi.log_error('TV interface failed to open: ' + traceback.format_exc())
            raise

    def _init(self):
        if self._skin_reloaded():
            self._reopen_after_skin_reload()
            return
        if self._columns_changed():  # changed while the window was open behind
            self._lay_out_again()
            return
        self._restart_plot_scroll()
        self._show_now_playing()
        if self.stack:  # back from playback or a dialog: Kodi rebuilt the window
            self._fill_rail()
            self._show_rows()
            focus, self._focus = self._focus, None
            if not self.screen.rows:
                self.setFocusId(RAIL)  # the layout focuses the rows, and an empty page has none
            elif focus is not None:
                # A window laid out again had empty rows when Kodi tried to focus them: focus them now.
                self.setFocusId(RAIL if focus == RAIL else ROWS[0])
            return
        self._guarded(self._load_rail)
        first = next((e for e in self.entries if e['target'].get('type') == 'browse'), None)
        if first:
            self._guarded(self._open_entry, first)

    def _below_home(self):
        """Whether a page other than the first menu entry's (YouTube's home) is shown."""
        home = next((e['id'] for e in self.entries if e['target'].get('type') == 'browse'), None)
        return bool(home and self.stack) and (len(self.stack) > 1 or self.current_entry != home)

    def _reopen_at_home(self, stop=False):
        """Close, for open_window to open a new window, which starts at YouTube's home. Kodi goes to its own home on
        this key after telling the window, so the window has to come back anyway."""
        if self._plot_timer:
            self._plot_timer.cancel()
        self.handover = {'watched': self.watched}
        if stop:  # before the new window looks for a playing video
            xbmc.Player().stop()
        self.close()

    def _watch_for_home(self):
        """While a video plays, stop it and come back at YouTube's home when Kodi goes from full screen straight to its
        own home. Only the Home key does that (Back and the video's end lead to this window), and Kodi doesn't tell
        this window about keys pressed in full screen."""
        monitor = xbmc.Monitor()
        before = xbmcgui.getCurrentWindowId()
        while self.now_playing and self.handover is None and related.tv_open():
            if monitor.waitForAbort(HOME_POLL):
                return
            now = xbmcgui.getCurrentWindowId()
            if (before in PLAYBACK_WINDOWS and now == KODI_HOME and kodi.setting_bool(HOME_SETTING) and
                    self.handover is None and related.tv_open()):
                self._reopen_at_home(stop=True)
                return
            before = now

    def onAction(self, action):  # noqa: N802
        if action.getButtonCode() == KEY_HOME and kodi.setting_bool(HOME_SETTING) and self._below_home():
            self._reopen_at_home()
            return
        if self._skin_reloaded():  # before onInit has seen it: touch no control
            self._reopen_after_skin_reload()
            return
        action_id = action.getId()
        focus = self.getFocusId()
        if focus == ROWS[0] and action_id in (ACTION_LEFT, ACTION_RIGHT, ACTION_UP, ACTION_DOWN):
            self._restart_plot_scroll()
        if action_id in ACTION_BACK:
            self._back(focus)
        elif focus == ROWS[0] and action_id == ACTION_DOWN:
            self._move(1)
        elif focus == ROWS[0] and action_id == ACTION_UP:
            self._move(-1)
        elif focus == ROWS[0] and action_id == ACTION_RIGHT:
            self._more_items()
        elif focus == ROWS[0] and action_id in ACTION_CONTEXT:
            self._context_menu()
        elif focus == RAIL and action_id in ACTION_CONTEXT:
            self._rail_menu()

    def _rail_menu(self):
        """The Now playing entry's menu: the playing video's comments or related videos in the player overlay, beside
        the video. Other rail entries have none."""
        position = self.getControl(RAIL).getSelectedPosition()
        entries = self._rail_entries()
        if not 0 <= position < len(entries) or entries[position]['id'] != items.NOW_PLAYING:
            return
        routes = ['overlay/comments', 'overlay/related']
        choice = xbmcgui.Dialog().contextmenu([kodi.string(30311), kodi.string(30104)])
        if choice >= 0:
            xbmc.executebuiltin('RunPlugin(%s)' % router.url_for(routes[choice]))

    def _restart_plot_scroll(self):
        """Make the next description wait its full pause before scrolling. Kodi's text box counts the pause
        from when its scroll condition turns true, not from when its text changes, so the condition (this
        property) goes off for a moment after each move."""
        if self._plot_timer:
            self._plot_timer.cancel()
        self.clearProperty(PLOT_SCROLL)
        self._plot_timer = threading.Timer(PLOT_SETTLE, self.setProperty, (PLOT_SCROLL, '1'))
        self._plot_timer.daemon = True
        self._plot_timer.start()

    def onClick(self, control_id):  # noqa: N802
        if self._skin_reloaded():  # before onInit has seen it: touch no control
            self._reopen_after_skin_reload()
            return
        if control_id == RAIL:
            position = self.getControl(RAIL).getSelectedPosition()
            entries = self._rail_entries()
            if 0 <= position < len(entries):
                self._guarded(self._open_entry, entries[position])
        elif control_id == ROWS[0]:
            row = self._row(0)
            position = self.getControl(ROWS[0]).getSelectedPosition()
            if row and 0 <= position < len(row.items):
                row.pos = position  # back from playback, the window is rebuilt on this tile
                self._guarded(self._activate, row.items[position])

    def _load_rail(self):
        entries, _ = self.pages.menu_entries()
        settings = {'id': 'settings', 'title': xbmc.getLocalizedString(5), 'target': {'type': 'settings'},
                    'thumb': '', 'art': items.icon('settings')}
        self.entries = list(entries) + _accounts_entries() + [settings]
        self._fill_rail()

    def _rail_entries(self):
        return ([items.now_playing_entry()] if self.now_playing else []) + self.entries

    def _fill_rail(self):
        rail = self.getControl(RAIL)
        keep = None
        if self.rail_ids and self.getFocusId() == RAIL:  # an entry coming or going must not move the viewer's place
            position = rail.getSelectedPosition()
            keep = self.rail_ids[position] if 0 <= position < len(self.rail_ids) else None
        rail.reset()
        entries = self._rail_entries()
        current = 0
        for index, entry in enumerate(entries):
            li = items.rail_item(entry)
            if self.current_entry and entry['id'] == self.current_entry:
                li.setProperty('current', '1')
                current = index
            rail.addItem(li)
        self.rail_ids = [entry['id'] for entry in entries]
        self._rail_filled = bool(entries)  # by this window: one opened again takes rail_ids over, not its rail
        if keep in self.rail_ids:
            current = self.rail_ids.index(keep)
        rail.selectItem(current)  # the rail opens on the page being shown

    def _show_now_playing(self):
        """Put the Now playing entry first in the rail while one of the add-on's videos plays (played as audio
        only too), and take it off when it stops."""
        if self.handover is not None:  # closed, and another window took its place
            return
        playing = bool(maintenance.playing_video())
        if playing == self.now_playing:
            return
        self.now_playing = playing
        if playing and not (self._home_watch and self._home_watch.is_alive()):
            self._home_watch = threading.Thread(target=self._watch_for_home, name='youtube-tv-home', daemon=True)
            self._home_watch.start()
        if self.entries:
            try:
                self._fill_rail()
            except RuntimeError:  # not on screen (full screen video) or closed: it fills the rail when it opens
                pass

    @staticmethod
    def _show_playback():
        """Bring the playing video to the front: full screen for a video, Kodi's player screen for sound only."""
        xbmc.executebuiltin('ActivateWindow(fullscreenvideo)' if xbmc.Player().isPlayingVideo()
                            else 'ActivateWindow(visualisation)')

    def _open_entry(self, entry):
        target = entry['target']
        kind = target.get('type')
        if kind == items.NOW_PLAYING:
            self._show_playback()
        elif entry['id'] == 'search' or kind == 'search':
            self._push(model.LocalScreen(entry['title'], self._search_rows), replace=True, entry='search')
        elif entry['id'] == 'shorts':
            xbmc.executebuiltin('RunPlugin(%s)' % router.url_for('shorts', params=target.get('params')))
        elif kind == 'accounts':
            before = auth.active_account()[0], auth.accounts()
            # The plugin's own account dialogs, run here so the window reloads once they are done.
            router.Plugin([router.url_for('accounts'), '-1', '']).accounts_menu()
            if (auth.active_account()[0], auth.accounts()) != before:
                self.stack = []
                self.current_entry = None
                self.watched = {}  # watched on the other account
                self._init()
        elif kind == 'settings':
            kodi.ADDON.openSettings()
            self._settings_changed()
        elif kind == 'local':
            self._push(model.LocalScreen(entry['title'], self._local_rows), replace=True, entry=entry['id'])
        elif kind == 'local_feed':
            self._push(model.LocalScreen(entry['title'], lambda: self._local_feed_screen_rows(target['feed'])),
                       replace=True, entry=entry['id'])
        elif kind == 'all_subscriptions':
            self._push(model.LocalScreen(entry['title'], self._all_feed_rows), replace=True, entry=entry['id'])
        elif kind == 'favourites':
            self._push(model.LocalScreen(entry['title'], self._favourite_rows), replace=True, entry=entry['id'])
        elif kind == 'browse':
            desc = {'ep': 'browse', 'id': target['browse_id'], 'params': target.get('params')}
            self._push(model.Screen(desc, entry['title'], self._load_page, self._keep(target['browse_id']),
                                    kodi.string(30134), kodi.string(30204)), replace=True, entry=entry['id'])

    def _settings_changed(self):
        """Apply settings changed meanwhile: the rail (hide Shorts), the watched threshold and the page's
        filters, by building the shown page again (from the cache, so it costs nothing), and the tile count,
        by laying the window out again."""
        relay_out = self._columns_changed()  # reads the settings afresh
        self.threshold = pages.watched_threshold()
        self._load_rail()
        self._rebuild_screen()
        if relay_out:
            self._lay_out_again()

    def _rebuild_screen(self):
        """Build the shown page again (from the cache when it holds it) and show it."""
        screen = self.screen
        if not screen:
            return
        if hasattr(screen, 'refresh'):
            screen.refresh()
        else:
            fresh = model.Screen(screen.desc, screen.title, self._load_page, self._keep(screen.desc.get('id')),
                                 kodi.string(30134), kodi.string(30204)).open()
            fresh.ensure(self.top)
            self.stack[-1] = fresh
            screen = fresh
        self.top = min(self.top, max(len(screen.rows) - 1, 0))
        self._show_rows()

    def _push(self, screen, replace=False, entry=None):
        self._busy(True)
        try:
            screen.open()
            screen.ensure(0)
        finally:
            self._busy(False)
        if self.stack:
            self.stack[-1].top = self.top
            row = self._row(0)
            if row:  # Back comes to this tile, however the new screen was opened
                row.pos = self.getControl(ROWS[0]).getSelectedPosition()
        if replace:
            self.stack = []
            self.current_entry = entry
            self._fill_rail()
        self.stack.append(screen)
        self.top = 0
        self._show_rows()
        self.setFocusId(ROWS[0] if screen.rows else RAIL)

    def _back(self, focus):
        if focus == RAIL or not self.entries:  # no rail to go back to (it failed to load): leave
            self.close()
        elif len(self.stack) > 1:
            self.stack.pop()
            screen = self.stack[-1]
            if hasattr(screen, 'refresh'):  # the search screen: a search just made goes to the top
                screen.refresh()
            self.top = min(getattr(screen, 'top', 0), max(len(screen.rows) - 1, 0))
            self._show_rows()
        else:
            self.setFocusId(RAIL)

    @property
    def screen(self):
        return self.stack[-1] if self.stack else None

    def _row(self, slot):
        screen = self.screen
        if not screen or self.top + slot >= len(screen.rows):
            return None
        return screen.rows[self.top + slot]

    def _show_rows(self):
        screen = self.screen
        self.setProperty('screen.title', screen.title if screen else '')
        self.setProperty('message', '' if not screen or screen.rows else screen.message or self._empty_message(screen))
        for slot, control_id in enumerate(ROWS):
            control = self.getControl(control_id)
            control.reset()
            row = self._row(slot)
            self.setProperty('row%d.title' % slot, row.title if row else '')
            if not row:
                continue
            if row.listitems is None:
                row.listitems = [self._tile(row, i) for i in row.items]
            control.addItems(row.listitems)
            control.selectItem(row.pos if slot == 0 else 0)
        self._describe_soon()
        self._banners_soon()

    def _empty_message(self, screen):
        """What to say on a page with nothing on it, as the plugin says it: the personal pages (FE...) are
        empty until you sign in."""
        if (screen.desc.get('id') or '').startswith('FE') and not self.pages.api.signed_in():
            return kodi.string(30125)
        return kodi.string(30124)

    def _move(self, step):
        screen = self.screen
        if not screen:
            return
        index = self.top + step
        if index < 0:
            return
        if index + model.LOOKAHEAD >= len(screen.rows) and screen.can_grow():
            self._guarded(screen.ensure, index)
        if index >= len(screen.rows):
            return
        row = self._row(0)
        if row:
            row.pos = self.getControl(ROWS[0]).getSelectedPosition()
        self.top = index
        self._show_rows()

    def _more_items(self):
        row = self._row(0)
        control = self.getControl(ROWS[0])
        if not row or not row.token or control.getSelectedPosition() < len(row.items) - MORE_AT:
            return
        fresh = self._guarded(self.screen.more_items, row) or []
        if fresh:
            new = [self._tile(row, i) for i in fresh]
            row.listitems.extend(new)
            position = control.getSelectedPosition()  # adding items binds the whole list again on its first tile
            control.addItems(new)
            control.selectItem(position)
            self._describe_soon()
            self._banners_soon()

    def _keep(self, browse_id=None):
        """The listing filter, with progress noted in this window applied first: YouTube's cached pages
        don't have it yet, and hide-watched should go by it."""
        keep = pages.item_filter(browse_id)

        def check(item):
            self._apply_watched(item)
            return keep(item)
        return check

    def _apply_watched(self, item):
        video_id = model.video_id_of(item)
        if video_id in self.watched:  # played since YouTube's page was fetched
            item['watched_pct'] = self.watched[video_id]

    def _tile(self, row, item):
        if item['kind'] == 'comment':
            return items.comment_tile(item)
        self._apply_watched(item)
        known = self.descriptions.get(router.video_id_of(item))
        fanart = self.banners.get(self._banner_channel(item, known))
        return items.tile(item, known, self.threshold, row.avatars, fanart)

    @staticmethod
    def _channel_of(item, known):
        """A video's channel, from its tile or else from its watch page (Home's tiles don't name it)."""
        return item.get('channel_id') or (known or {}).get('c') or ''

    @classmethod
    def _banner_channel(cls, item, known):
        """The channel whose banner is a tile's backdrop: a video's channel, the channel a tile opens, or
        the channel a Subscriptions tab narrows the feed to. '' for other tiles, and for videos whose channel
        isn't known yet."""
        if item['kind'] == 'video':
            return cls._channel_of(item, known)
        browse_id = (item['target'] or {}).get('browse_id') or ''
        if browse_id.startswith('UC'):
            return browse_id
        return item.get('channel_id') or '' if item['kind'] == 'tab' else ''

    def _activate(self, item):
        target = item['target'] or {}
        kind = item['kind']
        if kind == 'comment':
            self._open_comment(item)
        elif kind == 'action' and target['type'] == 'comments_order':
            self._switch_comment_order(target['order'])
        elif kind == 'action' and target['type'] == 'open_feed':
            self._push(model.LocalScreen(item['title'], lambda: self._local_feed_screen_rows(target['feed'])))
        elif kind == 'action':
            self._run_action(target['type'])
        elif kind == 'query':
            self._search(target['query'])
        elif kind == 'video':
            self._play(item)
        elif kind == 'playlist' or target.get('type') == 'play_playlist' or (
                target.get('type') == 'video' and target.get('playlist_id')):
            playlist_id = target.get('playlist_id') or (target.get('browse_id') or '')[2:] or item.get('id')
            if router.is_mix(playlist_id):
                xbmc.executebuiltin('RunPlugin(%s)' % router.url_for('play_playlist', list=playlist_id))
            elif target.get('type') == 'browse' and target.get('browse_id'):
                # Its own page, as the plugin opens it: not every playlist-like page is VL<id> (shows, podcasts).
                self._open_browse(target['browse_id'], target.get('params'), item['title'])
            else:
                self._open_browse('VL' + playlist_id, None, item['title'])
        elif target.get('type') == 'browse':
            self._open_browse(target['browse_id'], target.get('params'), item['title'])
        elif target.get('type') == 'search':
            self._push(model.Screen({'ep': 'search', 'q': target['query'], 'params': target.get('params')},
                                    target['query'], self._load_page, self._keep()))

    def _open_comments(self, item):
        """A video's comments as a screen of this window, Top first, or say the video has them turned off."""
        tokens = comments.order_tokens(self.pages.fetch({'ep': 'next', 'v': router.video_id_of(item)}))
        if not tokens:
            xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(30314),
                                          xbmcgui.NOTIFICATION_INFO, 3000)
            return
        self._push(self._comments_screen(item, tokens, comments.TOP))

    def _comments_screen(self, item, tokens, order):
        """The comments of a video (its tile's `item`) in `order`, headed by a tile for the other order when
        YouTube offers it."""
        if order not in tokens:
            order = comments.TOP
        other = comments.NEWEST if order == comments.TOP else comments.TOP
        switch = None
        if other in tokens:
            newest = other == comments.NEWEST
            switch = {'kind': 'action', 'title': kodi.string(30313 if newest else 30312),
                      'icon': 'history' if newest else 'sports', 'fanart': item.get('thumb') or '',
                      'target': {'type': 'comments_order', 'order': other}}
        screen = model.CommentsScreen(item['title'], tokens[order], self._comments_page,
                                      kodi.string(30312 if order == comments.TOP else 30313), switch,
                                      fanart=item.get('thumb') or '')
        screen.video, screen.tokens = item, tokens
        return screen

    def _switch_comment_order(self, order):
        """Show the comments in the other order, in place of the screen showing them."""
        screen = self._comments_screen(self.screen.video, self.screen.tokens, order)
        self._busy(True)
        try:
            screen.open()
            screen.ensure(0)
        finally:
            self._busy(False)
        self.stack[-1] = screen
        self.top = 0
        self._show_rows()
        self.setFocusId(ROWS[0])

    def _open_comment(self, item):
        """A comment with replies opens them, headed by the comment itself; any other comment (and that
        heading) shows its whole text."""
        comment = item['comment']
        if comment['replies_token'] and not item['heading']:
            self._push(model.CommentsScreen(self.screen.title, comment['replies_token'], self._comments_page,
                                            router.replies_label(comment['replies']), parent=comment['id'],
                                            fanart=item.get('fanart') or ''))
        else:
            xbmcgui.Dialog().textviewer(comment['author'], comment['text'])

    def _comments_page(self, token):
        return comments.parse_page(self.pages.fetch({'ep': 'next', 'ctoken': token}))

    def _search_rows(self):
        """The search screen: New search (and Clear when there is something to clear), then past searches."""
        past = self.pages._searches()
        actions = [{'kind': 'action', 'title': kodi.string(30101), 'icon': 'search',
                    'target': {'type': 'new_search'}, 'plot': kodi.string(30175)}]
        if past:
            actions.append({'kind': 'action', 'title': kodi.string(30171), 'icon': 'clear',
                            'target': {'type': 'clear_searches'},
                            'plot': kodi.formatted(30172, len(past))})
        rows = [model.Row(kodi.string(30100), actions)]
        if past:
            rows.append(model.Row(kodi.string(30174), [
                {'kind': 'query', 'title': query, 'target': {'type': 'search', 'query': query},
                 'plot': kodi.formatted(30176, query)} for query in past]))
        return rows

    def _local_rows(self):
        """The local subscriptions screen: Import (and New uploads, their feed, once there are channels), then the
        channels followed here, GRID_COLUMNS to a row."""
        followed = localsubs.channels()
        actions = [{'kind': 'action', 'title': kodi.string(30284), 'icon': 'subscriptions',
                    'target': {'type': 'import_local'}, 'plot': kodi.string(30285)}]
        actions.append({'kind': 'action', 'title': kodi.string(30421), 'icon': 'subscriptions',
                        'target': {'type': 'new_feed'}, 'plot': kodi.string(30424)})
        if followed:
            actions.append({'kind': 'action', 'title': kodi.string(30204), 'icon': 'subscriptions',
                            'target': {'type': 'local_feed'}, 'plot': kodi.string(30384)})
        actions.extend({'kind': 'action', 'title': feed['name'], 'icon': 'subscriptions',
                        'target': {'type': 'open_feed', 'feed': feed['id']}, 'plot': router.feed_plot(feed)}
                       for feed in localfeeds.feeds())
        rows = [model.Row('', actions)]
        tiles = [parser.channel_item(c['id'], c['title'], self.banners.avatar_address(c['id'])) for c in followed]
        for start in range(0, len(tiles), model.GRID_COLUMNS):
            rows.append(model.Row(kodi.string(30134) if start == 0 else '', tiles[start:start + model.GRID_COLUMNS],
                                  grid=True, avatars=True))
        return rows

    def _favourite_rows(self):
        """The favourites screen: the channels, then the playlists, then the videos kept here, each newest first,
        GRID_COLUMNS to a row; a message when there are none."""
        kept = favourites.entries()
        if not kept:
            return [model.Row('', [{'kind': 'action', 'title': kodi.string(30379), 'icon': 'library',
                                    'target': {'type': 'none'}, 'plot': ''}])]
        rows = []
        for kind, title_id in zip(favourites.KINDS, (30134, 30382, 30383)):
            tiles = [favourites.as_item(entry) for entry in kept if entry['kind'] == kind]
            for start in range(0, len(tiles), model.GRID_COLUMNS):
                rows.append(model.Row(kodi.string(title_id) if start == 0 else '',
                                      tiles[start:start + model.GRID_COLUMNS], grid=True, avatars=kind == 'channel'))
        return rows

    def _run_action(self, action):
        if action == 'new_search':
            query = xbmcgui.Dialog().input(kodi.string(30100))
            if query:
                self._search(query)
        elif action == 'clear_searches':
            if xbmcgui.Dialog().yesno(kodi.string(30171),
                                      kodi.string(30173)):
                maintenance.clear_search_history()
                self._refresh_screen()
        elif action == 'import_local':
            if router.import_local_subscriptions():
                self._refresh_screen()
        elif action == 'local_feed':
            self._push(model.LocalScreen(kodi.string(30204), self._local_feed_rows))
        elif action == 'new_feed':
            if router.new_feed():
                self._refresh_screen()

    def _local_feed_rows(self):
        """New uploads: the local subscriptions' newest uploads (see _feed_rows)."""
        return self._feed_rows(allsubs.local_ids())

    def _local_feed_screen_rows(self, feed_id):
        """A local feed: its channels' newest uploads (see _feed_rows), or how to add channels while it has none."""
        channel_ids = localfeeds.channel_ids(feed_id)
        if not channel_ids:
            return [model.Row('', [{'kind': 'action', 'title': kodi.string(30427), 'icon': 'subscriptions',
                                    'target': {'type': 'none'}, 'plot': ''}])]
        return self._feed_rows(channel_ids)

    def _all_feed_rows(self):
        """All subscriptions: the account's and the local subscriptions' newest uploads (see allsubs, _feed_rows)."""
        return self._feed_rows(allsubs.channel_ids(self.pages))

    def _feed_rows(self, channel_ids):
        """The channels' newest uploads (see localfeed), newest first, GRID_COLUMNS to a row; a message when there
        are none."""
        shown = localfeed.newest(channel_ids, localfeed.read_unread(channel_ids))[:LOCAL_FEED_TILES]
        router.remember_feed(self.descriptions, shown)
        tiles = [router.feed_item(video) for video in shown]
        if not tiles:
            return [model.Row('', [{'kind': 'action', 'title': kodi.string(30385), 'icon': 'subscriptions',
                                    'target': {'type': 'none'}, 'plot': ''}])]
        return [model.Row('', tiles[start:start + model.GRID_COLUMNS], grid=True)
                for start in range(0, len(tiles), model.GRID_COLUMNS)]

    def _search(self, query):
        self.pages._remember_search(query)
        self._push(model.Screen({'ep': 'search', 'q': query}, query, self._load_page, self._keep()))

    def _forget(self, query):
        self.pages._forget_search(query)
        self._refresh_screen()

    def _refresh_screen(self):
        screen = self.screen
        if hasattr(screen, 'refresh'):
            screen.refresh()
            self.top = min(self.top, max(len(screen.rows) - 1, 0))
            self._show_rows()

    def _open_browse(self, browse_id, params, title):
        desc = {'ep': 'browse', 'id': browse_id, 'params': params}
        self._push(model.Screen(desc, title, self._load_page, self._keep(browse_id),
                                kodi.string(30134), kodi.string(30204)))

    def _play(self, item, start=None, choose=False, other_mode=False, from_start=False):
        """Play a tile's video, from where it was left off when the viewer wants that. `choose` asks for
        the quality first; `other_mode` plays it the other way round from the Audio only setting; `from_start`
        plays a live stream from the start of what YouTube keeps of it rather than the live edge."""
        video_id = router.video_id_of(item)
        if start is None and item['duration'] and 0 < item['watched_pct'] < self.threshold:
            resume_at = item['duration'] * item['watched_pct'] // 100
            choice = xbmcgui.Dialog().contextmenu([resume_label(router.format_time(resume_at)),
                                                   xbmc.getLocalizedString(12021)])
            if choice < 0:
                return
            start = resume_at if choice == 0 else 0
        if other_mode:
            playback.request_mode(video_id, router.other_mode())
        in_watch_later = watchlater.tile_listed(item, self._screen_id())
        playback.request_fullscreen(video_id)
        xbmc.executebuiltin('PlayMedia(%s,noresume)' % router.url_for('play', v=video_id, t=start or None,
                                                              choose=1 if choose else None,
                                                              from_start=1 if from_start else None,
                                                              wl=1 if in_watch_later else None))
        if item['live'] or item.get('upcoming'):
            return  # a stream keeps no progress: its position is only where the live edge was
        threading.Thread(target=self._follow_playback, args=(video_id, item['title'], item['duration']),
                         name='youtube-tv-progress').start()

    def _follow_playback(self, video_id, title, duration=0):
        """Note how far into the video playback gets, then show it on its tiles. Kodi doesn't say where a
        video was stopped, so the position is read every couple of seconds while it plays."""
        player = xbmc.Player()
        monitor = xbmc.Monitor()

        def playing_this():
            try:
                playing = player.getPlayingFile() if player.isPlaying() else ''  # audio only counts too
            except RuntimeError:
                return False
            # A live stream plays YouTube's own manifest, whose address doesn't name the video.
            return bool(playing) and (video_id in playing or '/mpd/' not in playing)

        for _ in range(PLAY_WAIT * 2):
            if playing_this():
                break
            if monitor.waitForAbort(0.5):
                return
        else:
            return
        ends = self.watcher.ends
        position = total = 0
        while playing_this():
            try:
                position, total = player.getTime(), player.getTotalTime()
            except RuntimeError:
                break
            if monitor.waitForAbort(PLAY_POLL):
                return
        percent = model.watched_percent(position, total, duration)
        if percent:
            self._mark_watched(video_id, percent)
        if self.handover is not None:  # closed meanwhile: its controls are gone
            return
        if related.wanted() and self._ended_since(ends, monitor) and related.nothing_follows(monitor, player):
            self._show_related_after(video_id, title)
        self._reload_history(monitor)

    def _lists_history(self):
        """Whether the shown page lists the watch history that playback from here adds to: signed in, with
        Watch history on (the service tells YouTube what was watched)."""
        screen = self.screen
        return bool(screen and (getattr(screen, 'desc', None) or {}).get('id') in HISTORY_PAGES and
                    auth.active_account()[0] and kodi.setting_bool('report_history'))

    def _reload_history(self, monitor):
        """After playback, fetch the Library or History page again once YouTube has the watch, so the video
        moves to the front of History; the cached page would keep the old order for its PAGE_TTL. Nothing
        happens when another page shows by then, or playback started again."""
        if not self._lists_history():
            return
        shown = self.screen
        if monitor.waitForAbort(HISTORY_WAIT) or self.screen is not shown or xbmc.Player().isPlaying():
            return
        kodi.Cache.prune(0)  # the cached pages hold the old order
        self._guarded(self._rebuild_screen)

    def _ended_since(self, ends, monitor):
        """Whether Kodi said playback ended (played to the end, not stopped) since the watcher counted `ends`.
        Kodi may say so a moment after the player stops."""
        for _ in range(int(ENDED_WAIT / ENDED_STEP)):
            if self.watcher.ends > ends:
                return True
            if monitor.waitForAbort(ENDED_STEP):
                return False
        return self.watcher.ends > ends

    def _show_related_after(self, video_id, title):
        """The video's related videos, as its Related videos menu entry opens them, unless the window closed."""
        if not related.tv_open():
            return
        kodi.log('TV interface: showing related videos of %s' % video_id)
        self._guarded(self._open_related, video_id, title)

    def _open_related(self, video_id, title):
        """A video's related videos, as a screen titled after the video."""
        self._push(model.Screen({'ep': 'next', 'v': video_id}, title, self._load_page, self._keep()))

    def _mark_watched(self, video_id, percent):
        """Show new progress on every tile of this video, in place: the tiles are the window's own items."""
        self.watched[video_id] = percent
        known = self.descriptions.get(video_id)
        for screen in self.stack:
            for row, index in screen.find_video(video_id):
                item = row.items[index]
                item['watched_pct'] = percent
                if row.listitems and index < len(row.listitems):
                    li = row.listitems[index]
                    li.setProperty('progress', str(percent))
                    li.setProperty('plot', router.video_plot(item, known, self.threshold))

    def _context_menu(self):
        row = self._row(0)
        position = self.getControl(ROWS[0]).getSelectedPosition()
        if not row or not 0 <= position < len(row.items):
            return
        item = row.items[position]
        if item['kind'] == 'query':
            choices = [(kodi.string(30128), lambda: self._forget(item['title'])),
                       (kodi.string(30171), lambda: self._run_action('clear_searches'))]
            choice = xbmcgui.Dialog().contextmenu([label for label, _ in choices])
            if choice >= 0:
                choices[choice][1]()
            return
        if item['kind'] == 'action':
            if (item['target'] or {}).get('type') == 'open_feed':
                self._feed_menu(item['target']['feed'])
            return
        channel_id = self._menu_channel(item)
        choices = []
        hidden = self._hidden_menu() if item['kind'] == 'video' else frozenset()

        def offer(key, choice):
            """Add a choice unless the menu_hidden setting leaves its entry out of a video's menu."""
            if key not in hidden:
                choices.append(choice)

        if item['kind'] == 'video':
            video_id = router.video_id_of(item)
            if not item.get('upcoming'):
                offer('quality', (kodi.string(30184), lambda: self._play(item, choose=True)))
            if not item.get('upcoming') and not item['live']:
                offer('play_mode', (router.other_mode_label(), lambda: self._play(item, other_mode=True)))
            if item['live']:
                offer('from_start', (kodi.string(30344), lambda: self._play(item, from_start=True)))
            if not item.get('upcoming') and router.offers_external_player():
                label, action = router.external_player_entry(video_id)
                choices.append((label, lambda: xbmc.executebuiltin(action)))
            if not item.get('upcoming') and router.offers_kodi_player():
                label, kodi_action = router.kodi_player_entry(video_id)
                choices.append((label, lambda: xbmc.executebuiltin(kodi_action)))
            offer('related', (kodi.string(30104), lambda: self._open_related(video_id, item['title'])))
            if not item.get('upcoming'):
                offer('comments', (kodi.string(30311), lambda: self._open_comments(item)))
            if not item['live'] and not item['short']:
                chapters = 'RunPlugin(%s)' % router.url_for('chapters', v=video_id)
                offer('chapters', (kodi.string(30139), lambda: xbmc.executebuiltin(chapters)))
            if auth.active_account()[0] and not item.get('upcoming'):
                offer('rate', (kodi.string(30253),
                               lambda: xbmc.executebuiltin('RunPlugin(%s)' % router.url_for('rate', v=video_id))))
            entry = item.get('playlist_entry')
            if auth.active_account()[0]:
                offer('watch_later', self._watch_later_choice(item, video_id))
                label, action = router.save_to_playlist_entry(video_id)
                offer('save_to_playlist', (label, lambda: xbmc.executebuiltin(action)))
            if auth.active_account()[0] and entry and entry['playlist_id'] != WATCH_LATER:
                choices.append((router.remove_from_playlist_entry(entry)[0],
                                lambda: self._remove_from_playlist(entry)))
        if item['kind'] == 'playlist':
            choices.extend(self._playlist_play_choices(item))
        if item['kind'] == 'video' and not channel_id:  # the tile names no channel id: looked up once chosen
            offer('channel', (kodi.string(30103), lambda: self._go_to_channel_of(item)))
        elif channel_id and channel_id != self._screen_id():
            offer('channel', (kodi.string(30103),
                              lambda: self._open_browse(channel_id, None, item['channel'] or item['title'])))
        if channel_id and auth.active_account()[0]:
            offer('subscribe', self._subscription_choice(channel_id, item['channel'] or item['title']))
        if channel_id:
            offer('local_subscription', self._local_choice(channel_id, item['channel'] or item['title']))
            offer('local_feeds', (kodi.string(30420),
                                  lambda: router.choose_feeds(channel_id, item['channel'] or item['title'])))
        favourite = router.favourite_of(item, channel_id if item['kind'] == 'video' else None)
        if favourite:
            offer('favourite', self._favourite_choice(favourite))
        if not choices:
            return
        choice = xbmcgui.Dialog().contextmenu([label for label, _ in choices])
        if choice >= 0:
            self._guarded(choices[choice][1])

    @staticmethod
    def _playlist_play_choices(item):
        """A playlist tile's Play all, Shuffle and Play random (see router.playlist_play_entries); choosing the tile
        opens its page, as the plugin's listings do."""
        playlist_id = router.playlist_id_of(item)
        entries = router.playlist_play_entries(playlist_id) if playlist_id else []
        return [(label, lambda action=action: xbmc.executebuiltin(action)) for label, action in entries]

    def _feed_menu(self, feed_id):
        """A local feed tile's Rename feed and Delete feed, then the screen shown again."""
        choices = [(kodi.string(30428), router.rename_feed), (kodi.string(30429), router.delete_feed)]
        choice = xbmcgui.Dialog().contextmenu([label for label, _ in choices])
        if choice >= 0 and choices[choice][1](feed_id):
            self._refresh_screen()

    @staticmethod
    def _hidden_menu():
        """The video menu entries to leave out here: those the menu_hidden setting names, unless its subsetting keeps
        them in the TV interface (see router.hidden_menu_entries)."""
        return router.hidden_menu_entries() if kodi.setting_bool(router.MENU_HIDDEN_TV) else frozenset()

    def _menu_channel(self, item):
        """The channel a tile's menu is about: the one it is or names, else, for a video, the one its watch page
        named when that was read. '' when neither is known (Home's tiles name the channel but not its id)."""
        channel_id = router.channel_of(item)
        if channel_id or item['kind'] != 'video':
            return channel_id or ''
        return self._channel_of(item, self.descriptions.get(router.video_id_of(item)))

    def _go_to_channel_of(self, item):
        """Go to channel for a video whose channel id isn't known yet: read from its watch page now."""
        channel_id = describe.video_channel(router.video_id_of(item), self.descriptions)
        if not channel_id:
            return xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(30366),
                                                 xbmcgui.NOTIFICATION_ERROR, 4000)
        return self._open_browse(channel_id, None, item['channel'] or item['title'])

    def _watch_later_choice(self, item, video_id):
        """Save to Watch later, or for a tile listed there, Remove from Watch later, which takes it off in
        place like Remove from playlist."""
        if watchlater.tile_listed(item, self._screen_id()):
            return kodi.string(30260), lambda: self._remove_from_watch_later(video_id)
        label, action = router.watch_later_entry(video_id)
        return label, lambda: xbmc.executebuiltin(action)

    def _screen_id(self):
        """The browse id of the page shown, or None."""
        return self.screen.desc.get('id') if self.screen else None

    def _remove_from_playlist(self, entry):
        """Take a tile's video off the account's playlist shown, then show the playlist without it."""
        self.pages.api.remove_playlist_entry(entry['playlist_id'], entry['set_video_id'])
        self._show_removed(30281)

    def _remove_from_watch_later(self, video_id):
        """Take a tile's video off Watch later, then show the screen without it."""
        self.pages.api.remove_from_playlist(WATCH_LATER, video_id)
        self._show_removed(30262)

    def _show_removed(self, message):
        """Say a video was taken off a list, and show the screen again without it."""
        xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(message),
                                      xbmcgui.NOTIFICATION_INFO, 3000)
        kodi.Cache.prune(0)  # the cached page still lists it
        self._rebuild_screen()

    def _subscription_choice(self, channel_id, name):
        """Subscribe or Unsubscribe, run by the plugin so it asks, says what it did and drops the cached
        subscriptions."""
        label, action = router.subscription_entry(channel_id, name, channel_id in self.pages.subscribed())
        return label, lambda: xbmc.executebuiltin(action)

    def _local_choice(self, channel_id, name):
        """Add to local subscriptions, or Remove from them (then show the local screen without it)."""
        listed = channel_id in localsubs.ids()
        label = router.local_subscription_entry(channel_id, name, listed)[0]
        if listed:
            return label, lambda: self._remove_local(channel_id, name)
        return label, lambda: router.add_local_subscription(channel_id, name)

    def _remove_local(self, channel_id, name):
        if router.remove_local_subscription(channel_id, name):
            self._refresh_screen()

    def _favourite_choice(self, entry):
        """Add to favourites, or Remove from favourites (then show the screen without it, the favourites' own)."""
        listed = (entry['kind'], entry['id']) in favourites.kept_keys()
        label = router.favourite_entry(entry, listed)[0]
        if listed:
            return label, lambda: self._remove_favourite(entry)
        return label, lambda: self._add_favourite(entry)

    def _add_favourite(self, entry):
        if favourites.add(entry):
            xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.formatted(30380, entry['title']),
                                          xbmcgui.NOTIFICATION_INFO, 3000)

    def _remove_favourite(self, entry):
        if favourites.remove(entry['kind'], entry['id']):
            self._refresh_screen()

    def _describe_soon(self):
        """Read the watch pages of the shown rows' videos in the background, then fill in their details."""
        if not describe.enabled():
            return
        rows = [r for r in (self._row(0), self._row(1)) if r and r.listitems]
        wanted = []
        for row in rows:
            for item, li in zip(row.items, row.listitems):
                video_id = router.video_id_of(item) if item['kind'] == 'video' else None
                if video_id and video_id not in self._described and not item.get('upcoming'):
                    self._described.add(video_id)
                    wanted.append((video_id, item, li))
        if wanted:
            threading.Thread(target=self._describe, args=(wanted,), name='youtube-tv-describe').start()

    def _describe(self, wanted):
        try:
            describe.fetch_all([video_id for video_id, _, _ in wanted], self.descriptions)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('TV interface: descriptions failed: %s' % exc)
        for video_id, item, li in wanted:
            known = self.descriptions.get(video_id)
            if known:
                li.setProperty('plot', router.video_plot(item, known, self.threshold))
            else:
                self._described.discard(video_id)  # not read this time: try again when it is shown next
        self._banners_soon()  # the watch pages name the channels of tiles that didn't

    def _shown_tiles(self):
        """(key, channel id, tile) for the shown rows' tiles whose backdrop is a channel banner: videos,
        keyed by video id, and channels, keyed by channel id. The channel id is '' while unknown."""
        for row in (self._row(0), self._row(1)):
            if not row or not row.listitems:
                continue
            for item, li in zip(row.items, row.listitems):
                if item['kind'] == 'video':
                    video_id = router.video_id_of(item)
                    if video_id:
                        yield video_id, self._banner_channel(item, self.descriptions.get(video_id)), li
                else:
                    channel_id = self._banner_channel(item, None)
                    if channel_id:
                        yield channel_id, channel_id, li

    def _banners_soon(self):
        """Look up the channel banners of the shown videos and channels in the background and make them
        the tiles' fanart, the backdrop of the focused tile. Videos whose channel isn't known yet wait for
        their watch page."""
        wanted = []
        for key, channel_id, li in self._shown_tiles():
            if key not in self._bannered and channel_id.startswith('UC'):
                self._bannered.add(key)
                wanted.append((key, channel_id, li))
        if wanted:
            threading.Thread(target=self._show_banners, args=(wanted,), name='youtube-tv-art').start()

    def _show_banners(self, wanted):
        with self._banner_lock:
            try:
                self.banners.fetch_all([channel_id for _, channel_id, _ in wanted])
            except (InnerTubeError, http.HTTPError) as exc:
                kodi.log('TV interface: banners failed: %s' % exc)
            for key, channel_id, li in wanted:
                if channel_id in self.banners.unknown([channel_id]):
                    self._bannered.discard(key)  # not looked up this time: try again when shown next
                    continue
                banner = self.banners.get(channel_id)
                if banner:
                    relay.set_art(li, {'fanart': banner})

    def _load_page(self, desc):
        return parser.parse_page(self.pages.fetch(desc))

    def _busy(self, on):
        self.setProperty('busy', kodi.string(30170) if on else '')

    def _guarded(self, func, *args):
        """Run func, showing a short message instead of failing when YouTube can't be reached."""
        self._busy(True)
        try:
            return func(*args)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('TV interface: %s' % exc)
            xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), router.error_message(exc),
                                          xbmcgui.NOTIFICATION_ERROR, 4000)
        except auth.AuthError:
            xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(30132),
                                          xbmcgui.NOTIFICATION_ERROR, 4000)
        finally:
            self._busy(False)
        return None
