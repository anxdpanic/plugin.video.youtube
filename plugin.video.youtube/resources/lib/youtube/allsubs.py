# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""All subscriptions: the account's subscriptions and the local ones (see localsubs) as one feed, newest first, as
earlier versions' Subscriptions listed them with their bookmarks. Uploads come from each channel's feed (see
localfeed), as Local subscriptions' New uploads does, so the two kinds sort together by when they were published.
An entry of the main menu when the all_subscriptions setting is on."""
from . import http, kodi, localfeeds, localsubs
from .innertube import InnerTubeError

SETTING = 'all_subscriptions'


def enabled():
    return kodi.setting_bool(SETTING)


def merge(local_ids, account_ids):
    """The channel ids of both, each once: the local ones first, then the account's."""
    seen = set()
    merged = []
    for channel_id in list(local_ids) + list(account_ids):
        if channel_id not in seen:
            seen.add(channel_id)
            merged.append(channel_id)
    return merged


def account_ids(pages):
    """The signed-in account's channel ids (see pages.Pages.subscribed); none when signed out or unread."""
    try:
        return list(pages.subscribed()) if pages.api.signed_in() else []
    except (InnerTubeError, http.HTTPError) as exc:
        kodi.log('no subscriptions for All subscriptions: %s' % exc)
        return []


def local_ids():
    return [channel['id'] for channel in localsubs.channels()]


def channel_ids(pages):
    """The channels All subscriptions lists: the local ones and the account's."""
    return merge(local_ids(), account_ids(pages))


def followed(pages):
    """The channels whose feeds the service keeps (see localfeed.Refresher): the local ones, the account's too
    while All subscriptions is on, and the local feeds' (see localfeeds)."""
    return merge(channel_ids(pages) if enabled() else local_ids(), localfeeds.all_channel_ids())
