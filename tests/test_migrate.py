import pytest
import xbmcaddon

from resources.lib.youtube import migrate

# What getSetting gives for version 7's hidden settings after a v7 user changed them.
V7_CHOICES = {
    migrate.FEATURES: 'avc1,hdr,mp4a,ac-3,ec-3,ttml',
    migrate.QUALITY: '3',
    migrate.SUBTITLES: '4',
}


@pytest.fixture
def settings(monkeypatch):
    """Version 8 settings at their defaults, version 7's at its defaults, and the carry-over not done."""
    for key, value in list(migrate.DEFAULTS.items()) + list(migrate.V7_DEFAULTS.items()):
        monkeypatch.setitem(xbmcaddon.SETTINGS, key, value)
    monkeypatch.setitem(xbmcaddon.SETTINGS, migrate.FLAG, False)
    return xbmcaddon.SETTINGS


def test_only_v7_settings_away_from_their_default_count_as_chosen(settings):
    assert migrate.changed_v7_settings() == {}
    settings[migrate.QUALITY] = '3'
    assert migrate.changed_v7_settings() == {migrate.QUALITY: '3'}


def test_a_v7_value_kodi_cant_give_counts_as_the_default(settings):
    settings[migrate.QUALITY] = ''  # not 0, which would read as 240p
    assert migrate.changed_v7_settings() == {}


def test_v7_choices_become_v8_settings(settings):
    settings.update(V7_CHOICES)
    migrate.run()
    assert settings['audio_codecs'] == 'mp4a,ac-3,ec-3'  # Opus was never ticked
    assert settings['video_codecs'] == 'avc1'
    assert settings['audio_surround'] is False and settings['allow_hdr'] is True and settings['codec'] == 'avc1'
    assert settings['max_quality'] == 720
    assert (settings['subs_mode'], settings['subs_asr'], settings['subs_format']) == ('preferred', False, 'ttml')
    assert settings[migrate.FLAG] is True


def test_settings_already_changed_in_v8_are_kept(settings):
    settings.update(V7_CHOICES)
    settings['max_quality'] = 1080
    migrate.run()
    assert settings['max_quality'] == 1080


def test_runs_once(settings):
    settings.update(V7_CHOICES)
    settings[migrate.FLAG] = True
    migrate.run()
    assert settings['max_quality'] == 0


def test_without_v7_choices_only_the_flag_is_set(settings):
    before = {key: settings[key] for key in migrate.DEFAULTS}
    migrate.run()
    assert {key: settings[key] for key in migrate.DEFAULTS} == before
    assert settings[migrate.FLAG] is True


@pytest.mark.parametrize('choice, expected', [
    ('0', {'subs_mode': 'off'}), ('1', {'subs_mode': 'all'}), ('2', {'subs_mode': 'preferred_en'}),
    ('3', {'subs_mode': 'preferred_en', 'subs_asr': False}), ('5', {'subs_mode': 'all'}), ('9', {}),
])
def test_v7_subtitle_choices(choice, expected):
    assert migrate.convert({migrate.SUBTITLES: choice}) == expected


def test_settings_xml_declares_v7_settings_with_their_defaults():
    import os
    import xml.etree.ElementTree as ET
    path = os.path.join(xbmcaddon.ADDON_PATH, 'resources', 'settings.xml')
    declared = {s.get('id'): s.findtext('default') for s in ET.parse(path).getroot().iter('setting')}
    assert {key: declared.get(key) for key in migrate.V7_DEFAULTS} == migrate.V7_DEFAULTS


def test_v7_rating_choices_carry_over(settings):
    settings[migrate.RATE] = 'true'
    settings[migrate.RATE_PLAYLISTS] = 'true'
    migrate.run()
    assert settings['rate_after_playback'] is True and settings['rate_playlists'] is True


def test_v7_filter_feature_becomes_remove_similar_streams(settings):
    """V7_CHOICES leaves out "filter", so the v7 user turned similar streams back on."""
    settings.update(V7_CHOICES)
    migrate.run()
    assert settings['remove_similar_streams'] is False


def test_v7_filter_left_on_keeps_the_v8_default(settings):
    settings[migrate.FEATURES] = 'avc1,hdr,mp4a,filter'
    migrate.run()
    assert settings['remove_similar_streams'] is True


def test_v7_audio_only_carries_over(settings):
    settings[migrate.AUDIO_ONLY] = 'true'
    migrate.run()
    assert settings['audio_only'] is True


def test_v7_multiple_video_codecs_carry_over_without_pinning_preferred_codec(settings):
    settings[migrate.FEATURES] = 'avc1,vp9,hdr,mp4a,opus,ac-3,ec-3,ssa,vtt,filter'
    migrate.run()
    assert settings['video_codecs'] == 'avc1,vp9'
    assert settings['codec'] == 'any'
