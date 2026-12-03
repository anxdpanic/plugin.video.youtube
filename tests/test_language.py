"""The language asked of YouTube, and reading its counts in Spanish."""
import json

import pytest
import xbmc

from resources.lib.youtube import innertube, kodi, parser


def kodi_language(monkeypatch, code, addon='resource.language.es_ar'):
    monkeypatch.setattr(xbmc, 'getLanguage', lambda fmt=0, region=False: code)
    monkeypatch.setattr(xbmc, 'executeJSONRPC', lambda request: json.dumps({'result': {'value': addon}}))
    return kodi.language()


@pytest.mark.parametrize('code, addon, expected', [
    ('-AR', 'resource.language.es_ar', ('es', 'AR')),  # what Kodi 21 answers for Spanish (Argentina)
    ('en-gb', 'resource.language.es_ar', ('en', 'GB')),  # a code Kodi does give is kept
    ('', 'resource.language.sr_rs@latin', ('sr', 'US')),
    ('', 'something else', ('en', 'US')),
])
def test_the_language_comes_from_kodis_language_addon_when_kodi_gives_no_code(monkeypatch, code, addon, expected):
    assert kodi_language(monkeypatch, code, addon) == expected


@pytest.mark.parametrize('code, expected', [
    ('en-Latn-GB', ('en', 'GB')),  # a script before the country
    ('sr-Latn', ('sr', 'US')),  # a script and no country
    ('es-419', ('es', 'US')),  # an area, not a country
    ('en_GB', ('en', 'GB')),
])
def test_the_country_is_the_tags_two_letter_part(monkeypatch, code, expected):
    assert kodi_language(monkeypatch, code) == expected


def test_the_region_setting_wins_when_it_is_a_country(monkeypatch):
    import xbmcaddon

    monkeypatch.setitem(xbmcaddon.SETTINGS, 'region', 'ca')
    assert kodi_language(monkeypatch, 'en-Latn-GB') == ('en', 'CA')
    monkeypatch.setitem(xbmcaddon.SETTINGS, 'region', '12')
    assert kodi_language(monkeypatch, 'en-Latn-GB') == ('en', 'GB')


def test_english_when_kodi_cant_say(monkeypatch):
    monkeypatch.setattr(xbmc, 'getLanguage', lambda fmt=0, region=False: '')
    monkeypatch.setattr(xbmc, 'executeJSONRPC', lambda request: '{"error": {}}')
    assert kodi.language() == ('en', 'US')


@pytest.mark.parametrize('text, number', [
    ('942\xa0K visualizaciones', 942000),
    ('1,4\xa0M de visualizaciones', 1400000),
    ('6,1 mil visualizaciones', 6100),
    ('384 mil visualizaciones', 384000),
    ('9,7 millones de visualizaciones', 9700000),
    ('1,8 mil millones de visualizaciones', 1800000000),
    ('148.794.974.561 visualizaciones', 148794974561),
    ('921 visualizaciones', 921),
    ('1.234 vistas', 1234),
    ('9,1\xa0K usuarios', 9100),
    ('4.56M subscribers', 4560000),
    ('1,234,567 views', 1234567),
    ('80\xa0M de vistas', 80000000),
    ('15\xa0k lo están viendo', 15000),
    ('9.1\xa0K lo están viendo', 9100),
    ('5 months ago', 5),
    ('sin números', 0),
])
def test_counts_are_read_in_english_and_spanish(text, number):
    assert parser.parse_count(text) == number


@pytest.mark.parametrize('channel', ['Entrevistas 2.0 Club', 'Santiago Cocina', 'Quehaceres', 'Un Suscriptor al Azar'])
def test_a_channel_name_is_not_taken_for_a_count(channel):
    assert not parser.is_count(channel)


@pytest.mark.parametrize('line, live', [
    ('15\xa0K usuarios', True), ('942\xa0K visualizaciones', False),
    ('15\xa0k lo están viendo', True), ('80\xa0M de vistas', False)])
def test_a_spanish_tile_gets_its_views_age_and_live_mark(line, live):
    item = parser._item_base('video', 'A video', '', {'type': 'video', 'video_id': 'abcdefghijk'})
    parser._apply_lines(item, [['Santiago Cocina'], [line, 'hace 5 meses']])
    assert (item['channel'], item['published'], item['live']) == ('Santiago Cocina', 'hace 5 meses', live)
    assert item['views'] == parser.parse_count(line)


@pytest.mark.parametrize('hl, gl, asked', [
    ('es', 'AR', 'es-419'), ('es', 'MX', 'es-419'), ('es', 'ES', 'es'), ('en', 'GB', 'en')])
def test_youtube_is_asked_for_latin_american_spanish_outside_spain(hl, gl, asked):
    assert innertube._youtube_language(hl, gl) == asked
