# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Carry over the choices v7 users made, once.

Version 7 kept its settings under other ids (kodion.*), and Kodi leaves them in the add-on's settings.xml
after the update, where version 8 never reads them. On its first start the service reads them from that
file and sets the matching version 8 settings. Only values the user changed are carried (Kodi marks the
others default="true"), and only into settings still at their version 8 default, so nothing set in
version 8 is overwritten. The v7_migrated flag keeps it from running again.
"""
import os
import xml.etree.ElementTree as ET

from . import kodi

FLAG = 'v7_migrated'
FEATURES = 'kodion.mpd.stream.features'
QUALITY = 'kodion.mpd.quality.selection'
SUBTITLES = 'kodion.subtitle.languages.num'

AUDIO_CODECS = ('mp4a', 'opus', 'ac-3', 'ec-3')
VIDEO_CODECS = ('avc1', 'vp9', 'av01')
# Version 7's Maximum video quality, by its list position.
QUALITY_HEIGHTS = (240, 360, 480, 720, 1080, 1440, 2160, 4320)
# Version 7's subtitle choice, by its list position: None, Prompt, preferred with an English fallback,
# the same without auto-generated tracks, preferred only without them, All -> (subs_mode, subs_asr).
SUBTITLE_CHOICES = (('off', None), ('all', None), ('preferred_en', None), ('preferred_en', False),
                    ('preferred', False), ('all', None))

# Version 8's defaults (as settings.xml has them): a setting still at its default may be set.
DEFAULTS = {
    'audio_codecs': 'mp4a,opus,ac-3,ec-3', 'audio_surround': True, 'allow_hdr': True, 'codec': 'any',
    'max_quality': 0, 'subs_mode': 'all', 'subs_asr': True, 'subs_format': 'vtt',
}


def changed_v7_settings(path):
    """{id: value} of the version 7 settings the user changed, from the add-on's settings.xml."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return {}
    return {node.get('id'): node.text or '' for node in root.iter('setting')
            if (node.get('id') or '').startswith('kodion.') and node.get('default') != 'true'}


def _from_features(features):
    """Version 8 settings from version 7's Stream features list."""
    found = set(features.split(','))
    new = {'audio_surround': 'ssa' in found, 'allow_hdr': 'hdr' in found}
    audio = [codec for codec in AUDIO_CODECS if codec in found]
    if audio:  # none ticked would leave nothing but the AAC fallback; keep all instead
        new['audio_codecs'] = ','.join(audio)
    video = [codec for codec in VIDEO_CODECS if codec in found]
    if len(video) == 1:
        new['codec'] = video[0]
    if 'ttml' in found and 'vtt' not in found:
        new['subs_format'] = 'ttml'
    return new


def _from_quality(value):
    try:
        return {'max_quality': QUALITY_HEIGHTS[int(value)]}
    except (ValueError, IndexError):
        return {}


def _from_subtitles(value):
    try:
        mode, asr = SUBTITLE_CHOICES[int(value)]
    except (ValueError, IndexError):
        return {}
    return {'subs_mode': mode} if asr is None else {'subs_mode': mode, 'subs_asr': asr}


def convert(old):
    """Version 8 settings for the changed version 7 ones."""
    new = {}
    if FEATURES in old:
        new.update(_from_features(old[FEATURES]))
    if QUALITY in old:
        new.update(_from_quality(old[QUALITY]))
    if SUBTITLES in old:
        new.update(_from_subtitles(old[SUBTITLES]))
    return new


def _current(key):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return kodi.setting_bool(key)
    if isinstance(default, int):
        return kodi.setting_int(key)
    return kodi.setting(key)


def _apply(key, value):
    if isinstance(value, bool):
        kodi.set_setting_bool(key, value)
    elif isinstance(value, int):
        kodi.set_setting_int(key, value)
    else:
        kodi.set_setting(key, value)


def run():
    if kodi.setting_bool(FLAG):
        return
    new = convert(changed_v7_settings(os.path.join(kodi.PROFILE, 'settings.xml')))
    for key, value in new.items():
        if _current(key) == DEFAULTS[key] and value != DEFAULTS[key]:
            kodi.log('carrying over the version 7 setting for %s: %r' % (key, value))
            _apply(key, value)
    kodi.set_setting_bool(FLAG, True)
