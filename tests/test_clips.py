"""Clips (youtube.com/clip/<id>, see clips.py and router.Plugin.clip)."""
import json

import xbmcgui
import xbmcplugin

from resources.lib.youtube import clips, http, innertube, router

# The watch endpoint's params YouTube gave for the clip in Cast Kodi's tests (15 seconds, from 5:00:25.741).
PARAMS = ('kgO5AQokVWdreEkwS3NkT1pBLVBxM3RVanVjYWliOGIxdGJpeExNWGh6EI2azAgYpY_NCCIN4pyC77iPIHp5dzAwMCp4MTUgc2Vjb25k'
          'cyDCtyBDbGlwcGVkIGJ5IERhbmllbCBKZW5zZW4gwrcgT3JpZ2luYWwgdmlkZW8gIklFTSBSaW8gMjAyMyAgLSBTZW1pIEZpbmFscyAt'
          'IEZVTEwgU0hPVyIgYnkgRVNMIENvdW50ZXItU3RyaWtl')


def test_a_clips_start_and_end_come_from_its_params():
    assert innertube.clip_range(PARAMS) == (18025.741, 18040.741)


def test_params_without_a_clip_give_none():
    for params in ('', 'EgIQAQ==', 'not base64!', 'kgMA'):
        assert innertube.clip_range(params) is None


def test_the_clip_is_resolved_from_its_address(monkeypatch):
    sent = []

    def request_json(url, data=None, headers=None, **kwargs):
        if 'navigation/resolve_url' not in url:
            return {}  # the visitor id asked for first
        sent.append(json.loads(data)['url'])
        return {'endpoint': {'watchEndpoint': {'videoId': '5C85S-RBm_I', 'params': PARAMS}}}
    monkeypatch.setattr(http, 'request_json', request_json)
    assert innertube.InnerTube().clip('UgkxI0KsdOZA') == ('5C85S-RBm_I', 18025.741, 18040.741)
    assert sent == ['https://www.youtube.com/clip/UgkxI0KsdOZA']


class ClipApi:
    def __init__(self, found):
        self.found = found

    def clip(self, clip_id):
        return self.found


def test_the_clip_route_plays_its_video_from_the_start_and_asks_to_stop_at_the_end(monkeypatch):
    played = []
    monkeypatch.setattr(router.Plugin, 'play', lambda self: played.append(dict(self.params)))
    plugin = router.Plugin([router.BASE_URL + 'clip/', '1', '?id=Ugkx&incognito=1'])
    plugin.api = ClipApi(('5C85S-RBm_I', 18025.741, 18040.741))
    plugin.clip()
    assert played == [{'id': 'Ugkx', 'incognito': '1', 'v': '5C85S-RBm_I', 't': '18025.741'}]
    assert json.loads(xbmcgui.Window(10000).getProperty(clips.END_PROPERTY)) == {'v': '5C85S-RBm_I', 'end': 18040.741}


def test_a_clip_that_cant_be_found_says_so(monkeypatch):
    xbmcplugin.RESOLVED.clear()
    plugin = router.Plugin([router.BASE_URL + 'clip/', '1', '?id=Ugkx'])
    plugin.api = ClipApi(None)
    plugin.clip()
    assert xbmcplugin.RESOLVED[-1][0] is False


def test_playback_is_stopped_once_at_the_clips_end(monkeypatch):
    import xbmc
    watcher = clips.ClipEnd()
    times = iter([18030.0, 18040.2, 18040.9])
    stopped = []
    monkeypatch.setattr(watcher, 'getTime', lambda: next(times), raising=False)
    monkeypatch.setattr(watcher, 'stop', lambda: stopped.append(True), raising=False)
    monkeypatch.setattr(xbmc.Monitor, 'waitForAbort', lambda self, timeout=0: False)
    wanted = {'v': '5C85S-RBm_I', 'end': 18040.741}
    watcher.playing = wanted
    watcher._watch(wanted)
    assert stopped == [True] and watcher.playing is None
