import os

import pytest
import xbmcaddon

from resources.lib.youtube import kodi, migrate

V7_SETTINGS = '''<settings version="2">
    <setting id="kodion.setup_wizard">false</setting>
    <setting id="kodion.mpd.stream.features">avc1,hdr,mp4a,ac-3,ec-3,ttml</setting>
    <setting id="kodion.mpd.quality.selection">3</setting>
    <setting id="kodion.subtitle.languages.num">4</setting>
    <setting id="kodion.video.quality" default="true">3</setting>
</settings>
'''


@pytest.fixture
def v7_file(tmp_path, monkeypatch):
    path = tmp_path / 'settings.xml'
    path.write_text(V7_SETTINGS, encoding='utf-8')
    monkeypatch.setattr(kodi, 'PROFILE', str(tmp_path))
    for key, value in migrate.DEFAULTS.items():
        monkeypatch.setitem(xbmcaddon.SETTINGS, key, value)
    monkeypatch.setitem(xbmcaddon.SETTINGS, migrate.FLAG, False)
    return path


def test_only_changed_v7_settings_are_read(v7_file):
    old = migrate.changed_v7_settings(str(v7_file))
    assert 'kodion.video.quality' not in old  # default="true": never changed
    assert old['kodion.mpd.quality.selection'] == '3'


def test_v7_choices_become_v8_settings(v7_file):
    migrate.run()
    s = xbmcaddon.SETTINGS
    assert s['audio_codecs'] == 'mp4a,ac-3,ec-3'  # Opus was never ticked
    assert s['audio_surround'] is False and s['allow_hdr'] is True and s['codec'] == 'avc1'
    assert s['max_quality'] == 720
    assert (s['subs_mode'], s['subs_asr'], s['subs_format']) == ('preferred', False, 'ttml')
    assert s[migrate.FLAG] is True


def test_settings_already_changed_in_v8_are_kept(v7_file):
    xbmcaddon.SETTINGS['max_quality'] = 1080
    migrate.run()
    assert xbmcaddon.SETTINGS['max_quality'] == 1080


def test_runs_once(v7_file):
    xbmcaddon.SETTINGS[migrate.FLAG] = True
    migrate.run()
    assert xbmcaddon.SETTINGS['max_quality'] == 0


def test_without_v7_settings_only_the_flag_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(kodi, 'PROFILE', str(tmp_path))
    monkeypatch.setitem(xbmcaddon.SETTINGS, migrate.FLAG, False)
    assert not os.path.exists(tmp_path / 'settings.xml')
    migrate.run()
    assert xbmcaddon.SETTINGS[migrate.FLAG] is True


@pytest.mark.parametrize('choice, expected', [
    ('0', {'subs_mode': 'off'}), ('1', {'subs_mode': 'all'}), ('2', {'subs_mode': 'preferred_en'}),
    ('3', {'subs_mode': 'preferred_en', 'subs_asr': False}), ('5', {'subs_mode': 'all'}), ('9', {}),
])
def test_v7_subtitle_choices(choice, expected):
    assert migrate.convert({migrate.SUBTITLES: choice}) == expected
