import json

import pytest
import xbmc
import xbmcgui

from resources.lib.youtube import overlay, seekpreview

BASE = 'https://i.ytimg.com/sb/abcdefghijk/storyboard3_L$L/$N.jpg?sqp=-oaymwE'
# As the iOS and Android clients sent it for a 5:43:54 video: a level of 100 frames over the whole video, then
# two of a frame every 10 seconds.
SPEC = BASE + '|48#27#100#10#10#0#default#s0|80#45#2065#10#10#10000#M$M#s1|160#90#2065#5#5#10000#M$M#s2'


def response(spec=SPEC, length='20634'):
    return {'storyboards': {'playerStoryboardSpecRenderer': {'spec': spec}},
            'videoDetails': {'videoId': 'abcdefghijk', 'lengthSeconds': length}}


def home(key):
    return xbmcgui.Window(10000).getProperty(key)


@pytest.fixture(autouse=True)
def no_preview():
    seekpreview.clear()
    yield
    seekpreview.clear()


def test_board_takes_the_largest_level_a_skin_lays_out():
    board = seekpreview.board(response())
    assert board == {'url': BASE.replace('$L', '2').replace('$N', 'M$M') + '&sigh=s2', 'frames': 2065,
                     'columns': 5, 'rows': 5, 'width': 160, 'duration': 20634}


def test_no_board_without_a_level_to_show():
    assert seekpreview.board({}) is None  # a live stream, or no storyboard
    assert seekpreview.board(response(length='0')) is None
    assert seekpreview.board(response(BASE + '|80#45#2065#10#10#10000#M$M#s1')) is None  # only 10 x 10 grids
    assert seekpreview.board(response(BASE + '|90#160#60#5#5#1000#M$M#s1')) is None  # a vertical video's frames
    assert seekpreview.board(response('|160#90#2065#5#5#10000#M$M#s2')) is None  # no sheet address
    assert seekpreview.board(response('https://evil.example/sb/L$L/$N.jpg|160#90#60#5#5#1000#M$M#s1')) is None
    assert seekpreview.board(response('http://i.ytimg.com/sb/L$L/$N.jpg|160#90#60#5#5#1000#M$M#s1')) is None
    assert seekpreview.board(response(BASE + '|160#90#60#5#5#1000#M$M\r\nX:1#s1')) is None
    assert seekpreview.board(response(BASE + '|160#90#60#5#5#1000#M$M#s1\nX:1')) is None


def test_frame_at_finds_the_sheet_and_place():
    board = seekpreview.board(response())
    sheet = board['url'].replace('$M', '%d')
    assert seekpreview.frame_at(board, 0) == (sheet % 0, 0, 0)
    assert seekpreview.frame_at(board, 260) == (sheet % 1, 1, 0)  # frame 26: the second sheet's second
    assert seekpreview.frame_at(board, 20634) == (sheet % 82, 4, 2)  # the last frame, 2064
    assert seekpreview.frame_at(board, 99999) == (sheet % 82, 4, 2)


def test_seconds_of_kodis_time_labels():
    assert seekpreview.seconds_of('1:02:03') == 3723
    assert seekpreview.seconds_of('02:03') == 123
    assert seekpreview.seconds_of('') is None
    assert seekpreview.seconds_of('--:--') is None


class Ticks:
    """A monitor whose waits run `steps` in turn, one per wait."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def waitForAbort(self, timeout=0):  # noqa: N802 (Kodi API)
        if self.steps:
            self.steps.pop(0)()
        return False


def test_follow_names_the_frame_being_sought_while_seeking(monkeypatch):
    board = seekpreview.board(response())
    seen = []

    def seek(label):
        monkeypatch.setitem(xbmc.CONDITIONS, 'Player.Seeking', bool(label))
        monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.SeekTime', label)

    def look():
        seen.append({key: home(key) for key in (seekpreview.GRID, seekpreview.COL, seekpreview.ROW, seekpreview.AT)}
                    if home(seekpreview.SHEET) else None)

    steps = [lambda: seek('04:20'), look, lambda: seek(''), look]
    plays = iter([True] * 4 + [False])
    seek('')
    seekpreview._follow(board, lambda: next(plays), Ticks(*[lambda step=step: step() for step in steps]))
    assert seen == [{seekpreview.GRID: '5', seekpreview.COL: '1', seekpreview.ROW: '0', seekpreview.AT: '1'}, None]
    assert not home(seekpreview.SHEET)  # cleared once the video stopped


def test_follow_keeps_the_frame_sought_while_kodi_carries_the_seek_out(monkeypatch):
    board = seekpreview.board(response())
    seen = []
    monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.Time', '03:12:42')

    def seek(label):
        monkeypatch.setitem(xbmc.CONDITIONS, 'Player.Seeking', bool(label))
        monkeypatch.setitem(xbmc.INFO_LABELS, 'Player.SeekTime', label)

    def look():
        seen.append((home(seekpreview.COL), home(seekpreview.ROW)) if home(seekpreview.SHEET) else None)

    # Seeking 2:30 ahead, then Kodi seeks: it names the time played (within a second) until the seek lands.
    steps = [lambda: seek('03:15:12'), look, lambda: seek('03:12:43'), look, lambda: seek(''), look]
    plays = iter([True] * 6 + [False])
    seek('')
    seekpreview._follow(board, lambda: next(plays), Ticks(*[lambda step=step: step() for step in steps]))
    assert seen == [('2', '4'), ('2', '4'), None]  # not 3:12:43's frame, column 2 of row 1


def test_the_play_route_hands_the_storyboard_to_the_service(monkeypatch):
    xbmcgui.Window(10000).clearProperty(overlay.VIDEO_PROPERTY)  # nothing playing yet
    started = []
    monkeypatch.setattr(seekpreview, 'follow', lambda board, playing, monitor=None: started.append((board, playing())))
    board = seekpreview.board(response())
    overlay.expect('abcdefghijk', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd', preview=board)
    assert json.loads(home(overlay.PENDING_PROPERTY))['preview'] == board
    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    overlay.NowPlaying().onAVStarted()
    assert started == [(board, True)]
    overlay.NowPlaying().onPlayBackStopped()


def test_the_same_videos_streams_starting_again_dont_follow_it_twice(monkeypatch):
    xbmcgui.Window(10000).clearProperty(overlay.VIDEO_PROPERTY)
    started = []
    monkeypatch.setattr(seekpreview, 'follow', lambda board, playing, monitor=None: started.append(board))
    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    board = seekpreview.board(response())
    for _ in range(2):
        overlay.expect('abcdefghijk', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd', preview=board)
        overlay.NowPlaying().onAVStarted()
    assert started == [board]
    overlay.NowPlaying().onPlayBackStopped()


def test_a_video_without_a_storyboard_starts_no_previews(monkeypatch):
    started = []
    monkeypatch.setattr(seekpreview, 'follow', lambda *args: started.append(args))
    overlay.expect('abcdefghijk', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    assert 'preview' not in json.loads(home(overlay.PENDING_PROPERTY))
    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd')
    overlay.NowPlaying().onAVStarted()
    assert started == []
    overlay.NowPlaying().onPlayBackStopped()
