# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Carry over the choices v7 users made, once.

Version 7 kept its settings under other ids (kodion.*). Kodi keeps their saved values after the update,
and settings.xml declares the ones used here as hidden settings with version 7's defaults, so getSetting
reads them. On its first start the service sets the matching version 8 settings from those that differ
from version 7's default (the user's own choices), and only where the version 8 setting is still at its
default, so nothing set in version 8 is overwritten. The v7_migrated flag keeps it from running again.
"""
from . import kodi

FLAG = 'v7_migrated'
FEATURES = 'kodion.mpd.stream.features'
QUALITY = 'kodion.mpd.quality.selection'
SUBTITLES = 'kodion.subtitle.languages.num'
RATE = 'youtube.post.play.rate'
RATE_PLAYLISTS = 'youtube.post.play.rate.playlists'
AUDIO_ONLY = 'kodion.audio_only'

AUDIO_CODECS = ('mp4a', 'opus', 'ac-3', 'ec-3')
VIDEO_CODECS = ('avc1', 'vp9', 'av01')
# Version 7's Maximum video quality, by its list position.
QUALITY_HEIGHTS = (240, 360, 480, 720, 1080, 1440, 2160, 4320)
# Version 7's subtitle choice, by its list position: None, Prompt, preferred with an English fallback,
# the same without auto-generated tracks, preferred only without them, All -> (subs_mode, subs_asr).
SUBTITLE_CHOICES = (('off', None), ('all', None), ('preferred_en', None), ('preferred_en', False),
                    ('preferred', False), ('all', None))

# Version 7's defaults, as its settings.xml had them (and this one's hidden copies do), as text.
V7_DEFAULTS = {
    FEATURES: 'avc1,vp9,av01,hdr,hfr,3d,vr,prefer_dub,prefer_auto_dub,vorbis,mp4a,ssa,ac-3,ec-3,dts,vtt,filter',
    QUALITY: '4',
    SUBTITLES: '0',
    RATE: 'false',
    RATE_PLAYLISTS: 'false',
    AUDIO_ONLY: 'false',
}

# Version 8's defaults (as settings.xml has them): a setting still at its default may be set.
DEFAULTS = {
    'video_codecs': 'avc1,vp9,av01',
    'audio_codecs': 'mp4a,opus,ac-3,ec-3', 'audio_surround': True, 'allow_hdr': True, 'codec': 'any',
    'max_quality': 0, 'subs_mode': 'all', 'subs_asr': True, 'subs_format': 'vtt',
    'rate_after_playback': False, 'rate_playlists': False, 'remove_similar_streams': True, 'audio_only': False,
}


def _read(key, default):
    """A version 8 setting's value, of the same type as `default`."""
    if isinstance(default, int):
        return kodi.setting_int(key)
    return kodi.setting(key)


def changed_v7_settings():
    """{id: value} of the version 7 settings whose value isn't version 7's default. They're read as text, so
    a value Kodi can't give (empty) counts as the default rather than as 0."""
    changed = {}
    for key, default in V7_DEFAULTS.items():
        value = kodi.setting(key) or default
        if value != default:
            changed[key] = value
    return changed


def _from_features(features):
    """Version 8 settings from version 7's Stream features list."""
    found = set(features.split(','))
    new = {'audio_surround': 'ssa' in found, 'allow_hdr': 'hdr' in found,
           'remove_similar_streams': 'filter' in found}
    audio = [codec for codec in AUDIO_CODECS if codec in found]
    if audio:  # none ticked would leave nothing but the AAC fallback; keep all instead
        new['audio_codecs'] = ','.join(audio)
    video = [codec for codec in VIDEO_CODECS if codec in found]
    if video:
        new['video_codecs'] = ','.join(video)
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
    if RATE in old:
        new['rate_after_playback'] = old[RATE] == 'true'
    if RATE_PLAYLISTS in old:
        new['rate_playlists'] = old[RATE_PLAYLISTS] == 'true'
    if AUDIO_ONLY in old:
        new['audio_only'] = old[AUDIO_ONLY] == 'true'
    return new


def _current(key):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return kodi.setting_bool(key)
    return _read(key, default)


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
    new = convert(changed_v7_settings())
    for key, value in new.items():
        if _current(key) == DEFAULTS[key] and value != DEFAULTS[key]:
            kodi.log('carrying over the version 7 setting for %s: %r' % (key, value))
            _apply(key, value)
    kodi.set_setting_bool(FLAG, True)
