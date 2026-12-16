# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Thin helpers around the Kodi API: settings, strings, paths, logging, JSON storage."""
import hashlib
import json
import os
import time

import xbmc
import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo('path'))
CACHE_DIR = os.path.join(PROFILE, 'cache')
# Files the local HTTP service serves (manifests, subtitle lists) live in Kodi's temp folder.
TEMP_DIR = os.path.join(xbmcvfs.translatePath('special://temp/'), ADDON_ID)
LEGACY_TEMP_DIR = os.path.join(PROFILE, 'temp')
# The Debug logging setting: the add-on's own lines with Kodi's debug logging (as Kodi logs any add-on), always
# (at info level, so they're in the log without Kodi's debug logging), or never. Errors are always logged.
LOG_SETTING = 'debug_logging'
LOG_WITH_KODI, LOG_ALWAYS, LOG_OFF = 0, 1, 2


def refresh():
    """Read settings and strings afresh from here on. With reuselanguageinvoker on, Kodi keeps this module
    loaded between plugin runs, and an Addon object can go on answering with the settings it read when it
    was made; the long-running service and TV window call this after the settings change."""
    global ADDON
    ADDON = xbmcaddon.Addon(ADDON_ID)


def log(msg):
    """Log one of the add-on's own lines, as the Debug logging setting says (see log_level)."""
    level = log_level()
    if level is not None:
        xbmc.log('[%s] %s' % (ADDON_ID, msg), level)


def log_level():
    """Kodi's log level for the add-on's own lines: debug, which Kodi only writes with its debug logging on (the
    default); info, which it always writes; or None, for none at all."""
    choice = setting_int(LOG_SETTING)
    if choice == LOG_ALWAYS:
        return xbmc.LOGINFO
    return None if choice == LOG_OFF else xbmc.LOGDEBUG


def log_error(msg):
    """Log a real failure, whatever the Debug logging setting."""
    xbmc.log('[%s] %s' % (ADDON_ID, msg), xbmc.LOGERROR)


def string(string_id):
    return ADDON.getLocalizedString(string_id)


def formatted(string_id, *args):
    """A localised string with %-placeholders filled in. A translation whose placeholders don't match the
    arguments is shown as it is, rather than raising inside a dialog or listing."""
    label = string(string_id)
    try:
        return label % args
    except (TypeError, ValueError):
        log('string %d does not fit its arguments: %r' % (string_id, label))
        return label


def setting(key):
    return ADDON.getSetting(key)


def setting_bool(key):
    return ADDON.getSettingBool(key)


def setting_int(key):
    try:
        return ADDON.getSettingInt(key)
    except (RuntimeError, TypeError):
        return 0


def set_setting(key, value):
    ADDON.setSetting(key, value)


def set_setting_bool(key, value):
    ADDON.setSettingBool(key, value)


def set_setting_int(key, value):
    ADDON.setSettingInt(key, value)


def icon_path(name):
    return os.path.join(ADDON_PATH, 'resources', 'media', name)


def _gui_language():
    """The language code in the name of Kodi's language add-on ('es' from resource.language.es_ar), or ''.
    For some regional languages, such as Spanish (Argentina), Kodi has no code to give and answers '-AR'."""
    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue',
               'params': {'setting': 'locale.language'}}
    try:
        value = json.loads(xbmc.executeJSONRPC(json.dumps(request)))['result']['value']
    except (ValueError, KeyError, TypeError):
        return ''
    name = value.rpartition('.')[2] if isinstance(value, str) else ''
    code = name.split('_')[0].split('@')[0].lower()
    return code if 2 <= len(code) <= 3 and code.isalpha() else ''


def _country(subtags):
    """The country in a language tag's subtags after the language: the first of two letters ('GB' from
    en-Latn-GB). Scripts (Latn) and numeric areas (419) aren't countries, and YouTube answers a request for a
    playlist with "invalid argument" when given one as gl."""
    return next((tag.upper() for tag in subtags if len(tag) == 2 and tag.isalpha()), '')


def language():
    """Kodi UI language as (hl, gl): ('en', 'GB'). Region setting overrides gl."""
    lang = xbmc.getLanguage(xbmc.ISO_639_1, True) or ''
    parts = lang.replace('_', '-').split('-')
    hl = parts[0].lower() or _gui_language() or 'en'
    return hl, _country([setting('region').strip()]) or _country(parts[1:]) or 'US'


def _ensure_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)


def load_json(name, default=None):
    path = os.path.join(PROFILE, name)
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {} if default is None else default


def save_json(name, data):
    _ensure_dir(PROFILE)
    path = os.path.join(PROFILE, name)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(data, handle)
    os.replace(tmp, path)


class Cache:
    """Small file cache so a page fetched for a shelf list can be reused when a shelf is opened."""

    folder = CACHE_DIR

    @classmethod
    def _path(cls, key):
        return os.path.join(cls.folder, hashlib.sha1(key.encode('utf-8')).hexdigest() + '.json')

    @classmethod
    def get(cls, key, ttl):
        path = cls._path(key)
        try:
            if time.time() - os.path.getmtime(path) > ttl:
                return None
            with open(path, encoding='utf-8') as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    @classmethod
    def set(cls, key, value):
        _ensure_dir(cls.folder)
        with open(cls._path(key), 'w', encoding='utf-8') as handle:
            json.dump(value, handle)

    @staticmethod
    def prune(max_age=86400):
        """Drop the pages older than max_age; LastingCache's entries stay (prune_dir leaves folders)."""
        prune_dir(CACHE_DIR, max_age)


class LastingCache(Cache):
    """Entries that don't change with the account's lists, kept where Cache.prune(0) (run when a list changes,
    and after every video for History) leaves them: the TV player's address (sts.py), read at most once a day.
    Pruned with the pages, it was read again after every video, and YouTube, which hands out more than one
    player version at a time, could answer with another one, which inputstream.sabr then prepared again
    before playing (24 s on a 32-bit ARM box, against 1 s with the one it had). Clear cache removes it too."""

    folder = os.path.join(CACHE_DIR, 'lasting')


def prune_dir(path, max_age):
    """Remove the files in path older than max_age seconds; folders in it are left as they are."""
    if not os.path.isdir(path):
        return
    now = time.time()
    for name in os.listdir(path):
        full = os.path.join(path, name)
        try:
            if not os.path.isdir(full) and now - os.path.getmtime(full) > max_age:
                os.remove(full)
        except OSError:
            pass


def temp_file(name):
    _ensure_dir(TEMP_DIR)
    return os.path.join(TEMP_DIR, name)
