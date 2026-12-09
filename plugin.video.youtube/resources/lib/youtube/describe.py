# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Descriptions for listed videos, fetched before the listing is shown.

List tiles carry no description, and each video's costs a watch page request, plus a small player request
for its upload date, which the watch page only gives as "3 months ago" in the viewer's language. They are
all fetched at once, in parallel, before the listing is drawn, so every view shows the full text straight
away and nothing refreshes afterwards. The requests go to youtubei.googleapis.com (see InnerTube.watch_page),
which takes a burst like this without the block page www.youtube.com answers bursts with."""
import datetime

from . import http, kodi, parser, tasks
from .innertube import InnerTube, InnerTubeError

WORKERS = 32


def enabled():
    return kodi.setting_bool('fetch_descriptions')


def utc(stamp):
    """'2026-07-30T06:13:49-07:00' as Kodi's setDateTime wants it, in UTC: '2026-07-30T13:13:49Z'.
    '' for anything else."""
    try:
        moment = datetime.datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return ''
    if moment.tzinfo is None:
        return ''
    return moment.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _upload_time(api, video_id):
    """The upload time, '' when it can't be read: the description is still worth keeping without it."""
    try:
        return api.upload_time(video_id)
    except (InnerTubeError, http.HTTPError) as exc:
        kodi.log('no upload date for %s: %s' % (video_id, exc))
        return ''


def wanted(entry):
    """Whether a video's stored entry still needs a read: its watch page wasn't read ('w'), or its upload
    date wasn't asked for ('q', added after the first watch pages were kept without dates)."""
    return not entry or not entry.get('w') or not (entry.get('p') or entry.get('q'))


def fetch_all(video_ids, store, fetch=None):
    """Fetch the watch pages of these videos in parallel and keep what they say in `store`.
    Returns how many were described. Videos whose page failed are left as they were."""
    todo = [v for v in dict.fromkeys(video_ids) if v]
    total = len(todo)
    if not todo:
        return 0
    if fetch is None:
        api = InnerTube()

        def fetch(video_id):
            uploaded = _upload_time(api, video_id)
            return dict(parser.video_details({}, api.watch_page(video_id)), date=uploaded[:10],
                        uploaded=utc(uploaded), date_read=1)

    def describe(video_id):
        # Kept even without a description, so it isn't read again.
        return dict(fetch(video_id), video_id=video_id)

    found = tasks.run_parallel(todo, describe, WORKERS, 'youtube-describe', 'description')
    if found:
        store.remember_all(found.values())
    kodi.log('read %d of %d watch pages' % (len(found), total))
    return len(found)


def video_channel(video_id, store, fetch=None):
    """A video's channel id, for Go to channel on a tile that names its channel but not the id (Home's rows): what
    its watch page said, read now when it wasn't yet, and kept in `store`. '' when it can't be read."""
    known = store.get(video_id) or {}
    if not known.get('c'):
        fetch_all([video_id], store, fetch)
        known = store.get(video_id) or {}
    return known.get('c') or ''
