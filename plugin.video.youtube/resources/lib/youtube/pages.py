# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Fetching YouTube's pages and the main menu, shared by the plugin's listings and the TV interface."""
import json

from . import allsubs, auth, icons, kodi, localfeeds, parser
from .innertube import InnerTube, InnerTubeError

PAGE_TTL = 600
GUIDE_TTL = 3600
# Pages that are about what was watched: watched videos stay on them even with hide_watched on.
NO_WATCHED_FILTER = ('FEhistory', 'FElibrary', 'FEmy_youtube', 'FEplaylist_aggregation', icons.FAVOURITES)
# Pages whose untitled rows are one feed, newest first, cut into rows of three, with titled side rows
# (Most relevant, Shorts) mixed in among them.
FEEDS = ('FEsubscriptions',)
# How a channel's Videos row points at its web Videos tab: the tab 'videos', newest first, uploads only.
# Its Popular videos and Past live streams rows point at the same tab, sorted or filtered otherwise.
VIDEOS_ROW_PARAMS = 'EgZ2aWRlb3MYAyAA'


def watched_threshold():
    return kodi.setting_int('watched_threshold') or 80


def item_filter(browse_id=None):
    """A test for the items a listing shows: Shorts and watched videos are left out when those settings are
    on (watched ones stay in History, the Library and playlists)."""
    hide_shorts = kodi.setting_bool('hide_shorts')
    hide_watched = (kodi.setting_bool('hide_watched') and browse_id not in NO_WATCHED_FILTER
                    and not (browse_id or '').startswith('VL'))
    threshold = watched_threshold()

    def keep(item):
        if hide_shorts and item['short']:
            return False
        return not (hide_watched and item['kind'] == 'video' and item['watched_pct'] >= threshold)
    return keep


def visible_shelves(page):
    shelves = page['shelves']
    if kodi.setting_bool('hide_shorts'):
        shelves = [s for s in shelves if not s['shorts']]
    return [s for s in shelves if s['items']]


def is_feed(browse_id):
    return browse_id in FEEDS


def split_feed(shelves):
    """(feed rows, side rows) of a feed page: its own untitled rows, and the titled ones such as
    Most relevant and Shorts, each in page order."""
    feed = [s for s in shelves if not s['title'] and not s['shorts']]
    side = [s for s in shelves if s['title'] or s['shorts']]
    return feed, side


def split_search(shelves):
    """(results, side rows) of a search page: the row of results, which is the one that pages (else the
    first row), and the rows beside it such as Shorts, Recently uploaded and Shows, each in page order."""
    paged = [s for s in shelves if s['continuation']]
    results = paged[:1] if len(paged) == 1 else shelves[:1]
    return results, [s for s in shelves if s not in results]


def videos_row(shelves, channel_id):
    """A channel page's Videos row (its uploads, newest first), or None."""
    for shelf in shelves:
        endpoint = shelf.get('endpoint') or {}
        if endpoint.get('browse_id') == channel_id and (endpoint.get('params') or '').startswith(VIDEOS_ROW_PARAMS):
            return shelf
    return None


def split_channel(shelves, channel_id):
    """(Videos row, side rows) of a channel page that has a Videos row: its uploads, and the rows
    beside it such as For You, Shorts and Playlists, each in page order."""
    videos = videos_row(shelves, channel_id)
    return [videos], [s for s in shelves if s is not videos]


def paged_token(shelves, page):
    """The token that continues these rows as one list: the one row that pages, else the page's own."""
    paged = [s for s in shelves if s['continuation']]
    return paged[0]['continuation'] if len(paged) == 1 else page['continuation']


def repeated(items, fresh):
    """Whether a continuation page only brought items already shown. The account's Playlists page
    (FEplaylist_aggregation) answers its continuation with the same playlists and yet another token, so
    paging on would never end."""
    return bool(items) and not fresh


def continued_rows(page):
    """The rows a continuation page continues. A row's continuation (search results) comes back
    with side rows such as Songs repeated on every page; keep to the row being paged."""
    shelves = [s for s in page['shelves'] if s['items']]
    if page['continuation'] or len(shelves) < 2:
        return shelves
    paged = [s for s in shelves if s['continuation']]
    return paged[:1] if len(paged) == 1 else shelves[:1]


def pinned_title(pin):
    """A pinned entry's title. One the add-on named keeps its string's id and is named afresh, so it follows
    the add-on's language; Subscriptions' channels pinned before that kept only the text, and are known by id."""
    label = pin.get('label') or (30134 if pin['id'] == icons.SUBSCRIBED_CHANNELS else None)
    return kodi.string(label) or pin['title'] if label else pin['title']


def pinned_entry(pin):
    """A pinned entry of the main menu: a page, or a local feed (named as it is now; None once it's deleted)."""
    if pin.get('feed'):
        feed = localfeeds.get(pin['feed'])
        return feed and {'id': pin['id'], 'title': feed['name'], 'thumb': icons.media('new_uploads.png'),
                         'channel': False, 'pinned': True, 'target': {'type': 'local_feed', 'feed': pin['feed']}}
    target = {'type': 'browse', 'browse_id': pin.get('browse_id') or pin['id'], 'params': pin.get('params')}
    if pin.get('tabs'):
        target['tabs'] = 1  # opens the page's tabs (Subscriptions' channels)
    return {'id': pin['id'], 'title': pinned_title(pin), 'thumb': pin.get('thumb', ''), 'target': target,
            'channel': False, 'pinned': True}


def local_subscriptions_entry():
    """The main menu's Local subscriptions, after YouTube's own entries."""
    return {'id': icons.LOCAL_SUBSCRIPTIONS, 'title': kodi.string(30283), 'thumb': '', 'target': {'type': 'local'},
            'channel': False}


def all_subscriptions_entry():
    """The main menu's All subscriptions (see allsubs), after Local subscriptions."""
    return {'id': icons.ALL_SUBSCRIPTIONS, 'title': kodi.string(30413), 'thumb': '',
            'target': {'type': 'all_subscriptions'}, 'channel': False}


def add_on_entries():
    """The main menu's entries of the add-on's own, after YouTube's: Local subscriptions, All subscriptions while
    its setting is on, and Favourites."""
    own = [local_subscriptions_entry()]
    if allsubs.enabled():
        own.append(all_subscriptions_entry())
    return own + [favourites_entry()]


def favourites_entry():
    """The main menu's Favourites, after Local subscriptions."""
    return {'id': icons.FAVOURITES, 'title': kodi.string(30378), 'thumb': '', 'target': {'type': 'favourites'},
            'channel': False}


def list_batch(page):
    """A continuation page as one list: its items and the token that continues them."""
    shelves = continued_rows(page)
    return [i for s in shelves for i in s['items']], paged_token(shelves, page)


class Pages:
    def __init__(self, api=None):
        self.api = api or InnerTube()

    @staticmethod
    def _state():
        return kodi.load_json('state.json', {})

    @staticmethod
    def _save_state(state):
        kodi.save_json('state.json', state)

    def _remember_search(self, query):
        state = self._state()
        history = [q for q in state.get('search_history', []) if q.lower() != query.lower()]
        state['search_history'] = [query] + history[:19]
        self._save_state(state)

    def _searches(self):
        return self._state().get('search_history', [])

    def _forget_search(self, query):
        state = self._state()
        state['search_history'] = [q for q in state.get('search_history', []) if q != query]
        self._save_state(state)

    @staticmethod
    def _account_key():
        return auth.active_account()[0] or 'guest'

    def fetch(self, desc, use_cache=True):
        """Fetch a page described by desc = {'ep': browse|search|next, ...}; cached briefly so opening
        a shelf from a page re-uses the response."""
        key = self._account_key() + ':' + json.dumps(desc, sort_keys=True)
        if use_cache:
            cached = kodi.Cache.get(key, PAGE_TTL)
            if cached is not None:
                return cached
        ep = desc['ep']
        token = desc.get('ctoken')
        if ep == 'browse':
            resp = self.api.browse(desc.get('id'), desc.get('params'), continuation=token)
        elif ep == 'search':
            resp = self.api.search(desc.get('q'), desc.get('params'), continuation=token)
        elif ep == 'channel_search':
            resp = self.api.channel_search(desc.get('id'), desc.get('q'), continuation=token)
        elif ep == 'next':
            resp = self.api.next(desc.get('v'), desc.get('list'), continuation=token)
        else:
            raise InnerTubeError('bad page %s' % ep)
        kodi.Cache.set(key, resp)
        return resp

    def guide(self):
        key = 'guide:' + self._account_key() + ':' + self.api.hl
        entries = kodi.Cache.get(key, GUIDE_TTL)
        if entries is None:
            entries = parser.parse_guide(self.api.guide())
            kodi.Cache.set(key, entries)
        return entries

    def subscribed(self):
        """Ids of the channels the signed-in account subscribes to. The Subscriptions page has a tab for
        each (the TV guide lists none); only the ids are kept, for as long as the guide."""
        key = 'subscriptions:' + self._account_key()
        ids = kodi.Cache.get(key, GUIDE_TTL)
        if ids is None:
            page = parser.parse_page(self.fetch({'ep': 'browse', 'id': 'FEsubscriptions'}))
            ids = [tab['channel_id'] for tab in page['tabs'] if tab.get('channel_id')]
            kodi.Cache.set(key, ids)
        return set(ids)

    def menu_entries(self, include_hidden=False):
        """Sidebar entries after the user's customisation (order, hidden, pinned channels)."""
        state = self._state().get('menu', {})
        guide = self.guide()
        entries = [e for e in guide if not e['channel']] + add_on_entries()
        channels = [e for e in guide if e['channel']]
        for pin in state.get('pinned', []):
            entry = pinned_entry(pin)
            if entry and not any(e['id'] == pin['id'] for e in entries):
                entries.append(entry)
        order = state.get('order', [])
        if order:
            rank = {entry_id: index for index, entry_id in enumerate(order)}
            entries.sort(key=lambda e: rank.get(e['id'], len(rank)))
        if not include_hidden:
            hidden = set(state.get('hidden', []))
            entries = [e for e in entries if e['id'] not in hidden]
            if kodi.setting_bool('hide_shorts'):
                entries = [e for e in entries if e['id'] != 'shorts']
        return entries, channels
