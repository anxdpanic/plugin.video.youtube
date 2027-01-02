# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Local subscriptions: channels followed in the add-on rather than on a YouTube account, so a guest can
follow channels too. They are kept in the Kodi profile, shared by every account, and can be filled from a
Google Takeout export of an account's subscriptions (the .zip, or the subscriptions.csv in it)."""
import csv
import io
import re
import zipfile

import xbmcvfs

from . import kodi

STORE = 'local_subscriptions.json'
CHANNEL_ID = re.compile(r'^UC[\w-]{22}$')
MAX_ZIP_CSVS = 64
MAX_ZIP_BYTES = 32 * 1024 * 1024


def channels():
    """The channels, [{'id', 'title'}], by title."""
    return sorted(_load(), key=lambda c: c['title'].lower())


def ids():
    return {c['id'] for c in _load()}


def add(new):
    """Add channels ([{'id', 'title'}]) not there yet; returns how many were added."""
    kept = _load()
    known = {c['id'] for c in kept}
    fresh = []
    for channel in new:
        if channel['id'] not in known:
            known.add(channel['id'])
            fresh.append({'id': channel['id'], 'title': channel['title']})
    if fresh:
        _save(kept + fresh)
    return len(fresh)


def remove(channel_id):
    _save([c for c in _load() if c['id'] != channel_id])


def _load():
    return kodi.load_json(STORE, {}).get('channels', [])


def _save(kept):
    kodi.save_json(STORE, {'channels': kept})


class ExportError(Exception):
    """A file that couldn't be read as a Takeout export."""


def read_export(path):
    """The channels in the Takeout export at `path` (any path Kodi can open)."""
    with xbmcvfs.File(path) as handle:
        data = bytes(handle.readBytes())
    if not data:
        raise ExportError('nothing read from %s' % path)
    return from_export(data)


def from_export(data):
    """The channels in a Takeout export: a .zip (the CSVs in it) or one CSV, as bytes."""
    try:
        if zipfile.is_zipfile(io.BytesIO(data)):
            return from_zip(data)
        if b'\x00' in data:  # a binary file: Python 3.9's csv refuses it, later ones read it as text
            raise ExportError('neither a zip nor a CSV')
        return from_csv(data.decode('utf-8-sig', 'replace'))
    except (zipfile.BadZipFile, csv.Error, OSError, RuntimeError) as exc:  # RuntimeError: an encrypted zip
        raise ExportError(str(exc)) from exc


def from_zip(data):
    """The channels in every CSV of a Takeout .zip. The folder and file names are in the account's
    language, so each CSV is read and only rows that name a channel are kept."""
    found = []
    csv_count = 0
    total_bytes = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.lower().endswith('.csv'):
                continue
            csv_count += 1
            if csv_count > MAX_ZIP_CSVS:
                raise ExportError('zip archive contains too many CSV files')
            remaining = MAX_ZIP_BYTES - total_bytes
            with archive.open(info) as member:
                raw = member.read(remaining + 1)
            if len(raw) > remaining:
                raise ExportError('zip archive exceeds maximum uncompressed size')
            total_bytes += len(raw)
            found += from_csv(raw.decode('utf-8-sig', 'replace'))
    return _unique(found)


def from_csv(text):
    """The channels in Takeout's subscriptions.csv: Channel Id, Channel Url, Channel Title. The header is
    in the account's language, so rows are kept by their first column being a channel id."""
    found = []
    for row in csv.reader(io.StringIO(text)):
        if row and CHANNEL_ID.match(row[0].strip()):
            channel_id = row[0].strip()
            title = row[2].strip() if len(row) > 2 else ''
            found.append({'id': channel_id, 'title': title or channel_id})
    return _unique(found)


def _unique(found):
    seen = set()
    return [c for c in found if not (c['id'] in seen or seen.add(c['id']))]
