import xbmc

from resources.lib.youtube import kodi


def test_log_is_debug_only():
    del xbmc.LOG[:]
    kodi.log('hello')
    assert xbmc.LOG == [(xbmc.LOGDEBUG, '[plugin.video.youtube] hello')]


def test_log_error_keeps_error_level():
    del xbmc.LOG[:]
    kodi.log_error('boom')
    assert xbmc.LOG == [(xbmc.LOGERROR, '[plugin.video.youtube] boom')]


def test_formatted_fills_placeholders(monkeypatch):
    import xbmcaddon
    monkeypatch.setitem(xbmcaddon.STRINGS, 30112, 'Angemeldet als %s')
    assert kodi.formatted(30112, 'Tim') == 'Angemeldet als Tim'


def test_formatted_shows_a_string_that_does_not_fit_as_it_is(monkeypatch):
    import xbmcaddon
    monkeypatch.setitem(xbmcaddon.STRINGS, 30112, 'Signed in')  # a translation that dropped the placeholder
    assert kodi.formatted(30112, 'Tim') == 'Signed in'
    monkeypatch.setitem(xbmcaddon.STRINGS, 30141, 'Watched %d%')  # a broken %
    assert kodi.formatted(30141, 40) == 'Watched %d%'


def test_used_string_ids_are_in_strings_po():
    """Every add-on string id the code asks for exists in strings.po."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent / 'plugin.video.youtube'
    po = (root / 'resources/language/resource.language.en_gb/strings.po').read_text(encoding='utf-8')
    defined = {int(i) for i in re.findall(r'msgctxt "#(\d+)"', po)}
    used = set()
    for path in root.rglob('*.py'):
        used.update(int(i) for i in re.findall(r'\b(?:string|formatted)\((3\d{4})\b',path.read_text(encoding='utf-8')))
    assert len(used) > 50
    assert used <= defined, sorted(used - defined)


def test_refresh_reads_the_add_on_afresh():
    """With reuselanguageinvoker on, this module outlives a settings change; refresh() makes a new Addon."""
    before = kodi.ADDON
    kodi.refresh()
    assert kodi.ADDON is not before


def test_run_refreshes_before_dispatch(monkeypatch):
    from resources.lib.youtube import router
    seen = []
    monkeypatch.setattr(kodi, 'refresh', lambda: seen.append('refresh'))
    monkeypatch.setattr(router.Plugin, 'dispatch', lambda self: seen.append('dispatch'))
    router.run(['plugin://plugin.video.youtube/', '1', ''])
    assert seen == ['refresh', 'dispatch']


def logged(monkeypatch, choice):
    """What kodi.log and kodi.log_error write with the Debug logging setting at `choice`: [(level, line)]."""
    import xbmcaddon
    monkeypatch.setitem(xbmcaddon.SETTINGS, kodi.LOG_SETTING, choice)
    del xbmc.LOG[:]
    kodi.log('a line')
    kodi.log_error('a failure')
    return xbmc.LOG[:]


def test_by_default_the_add_ons_lines_come_with_kodis_debug_logging(monkeypatch):
    assert logged(monkeypatch, kodi.LOG_WITH_KODI) == [(xbmc.LOGDEBUG, '[plugin.video.youtube] a line'),
                                                       (xbmc.LOGERROR, '[plugin.video.youtube] a failure')]


def test_always_writes_them_at_info_level_so_kodi_keeps_them(monkeypatch):
    assert logged(monkeypatch, kodi.LOG_ALWAYS)[0] == (xbmc.LOGINFO, '[plugin.video.youtube] a line')


def test_off_writes_none_of_them_but_still_the_errors(monkeypatch):
    assert logged(monkeypatch, kodi.LOG_OFF) == [(xbmc.LOGERROR, '[plugin.video.youtube] a failure')]
