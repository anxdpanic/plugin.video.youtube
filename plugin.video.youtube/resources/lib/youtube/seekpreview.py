# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Seek previews for skins: while the viewer seeks in one of the add-on's videos, the frame of YouTube's storyboard
at the time being sought, as YouTube's own players show over their seek bars.

A storyboard is a set of sheets, each a grid of small frames taken through the video at an even step. The player
response names it in storyboards.playerStoryboardSpecRenderer.spec: a sheet address with $L (the level), $N (the
sheet's name, in which $M is the sheet's number), then a level per | as
width#height#frames#columns#rows#interval#name#signature.

Kodi can't cut a frame out of a picture, so the service names the sheet and the frame's column and row in Home
window properties, and a skin shows the sheet, slid so that frame shows, in a control that clips it (a grouplist):

- SHEET: the sheet's address, while a seek is in progress (Player.Seeking); empty otherwise.
- GRID: its columns (and rows): 3 or 5; only those levels are used, with 16:9 frames.
- COL, ROW: the frame's column and row, from 0.
- AT: where the time sought is along the video, 0 to STEPS, for a skin to place the preview over its seek bar.

The service reads the time sought (Player.SeekTime) every POLL seconds while one of the add-on's videos plays."""
import threading

import xbmc
import xbmcgui

from . import kodi, relay

SHEET = 'plugin.video.youtube.seek_preview'
GRID = SHEET + '.grid'
COL = SHEET + '.col'
ROW = SHEET + '.row'
AT = SHEET + '.at'
GRIDS = (3, 5)  # the levels' grids a skin lays out
STEPS = 40  # AT runs from 0 to this
POLL = 0.1  # seconds between readings of the time sought
WIDE = 16 / 9.0


def board(player_resp):
    """The storyboard level a skin shows, from a player response: {'url' (with $M for the sheet), 'frames',
    'columns', 'rows', 'duration'}, the level with the largest frames among those whose grid is in GRIDS and whose
    frames are 16:9; None when the video has none (a live stream, or no storyboard)."""
    resp = player_resp or {}
    spec = ((resp.get('storyboards') or {}).get('playerStoryboardSpecRenderer') or {}).get('spec') or ''
    try:
        duration = int((resp.get('videoDetails') or {}).get('lengthSeconds') or 0)
    except ValueError:
        duration = 0
    parts = spec.split('|')
    if len(parts) < 2 or duration <= 0:
        return None
    probe = parts[0].replace('$L', '0').replace('$N', 'M0').replace('$M', '0')
    if not relay._is_image(probe):
        return None
    best = None
    for level, args in enumerate(parts[1:]):
        fields = args.split('#')
        if len(fields) != 8:
            continue
        if '\r' in fields[6] or '\n' in fields[6] or '\r' in fields[7] or '\n' in fields[7]:
            continue
        try:
            width, height, frames, columns, rows = (int(value) for value in fields[:5])
        except ValueError:
            continue
        if (columns != rows or columns not in GRIDS or frames <= 0 or height <= 0 or
                abs(width / float(height) - WIDE) > 0.05):
            continue
        url = parts[0].replace('$L', str(level)).replace('$N', fields[6]) + '&sigh=' + fields[7]
        if not relay._is_image(url.replace('$M', '0')):
            continue
        if best is None or width > best['width']:
            best = {'url': url, 'frames': frames, 'columns': columns, 'rows': rows, 'width': width,
                    'duration': duration}
    return best


def frame_at(board, seconds):
    """(sheet address, column, row) of the board's frame at `seconds` into the video."""
    frames = board['frames']
    index = min(frames - 1, max(0, int(seconds * frames / board['duration'])))
    sheet, place = divmod(index, board['columns'] * board['rows'])
    return board['url'].replace('$M', str(sheet)), place % board['columns'], place // board['columns']


def seconds_of(label):
    """Seconds in a time label as Kodi shows it (1:02:03, 02:03, 3); None when it isn't one."""
    total = 0
    try:
        for part in label.strip().split(':'):
            total = total * 60 + int(part)
    except ValueError:
        return None
    return total


def clear():
    window = xbmcgui.Window(10000)
    for key in (SHEET, GRID, COL, ROW, AT):
        window.clearProperty(key)


def show(board, seconds):
    """Name the frame at `seconds` for the skin."""
    url, column, row = frame_at(board, seconds)
    window = xbmcgui.Window(10000)
    window.setProperty(GRID, str(board['columns']))
    window.setProperty(COL, str(column))
    window.setProperty(ROW, str(row))
    window.setProperty(AT, str(min(STEPS, max(0, int(round(seconds * STEPS / float(board['duration'])))))))
    window.setProperty(SHEET, url)  # last: a skin shows the preview by it


def follow(board, playing, monitor=None):
    """In a thread of its own: while `playing()`, keep the properties on the frame being sought."""
    thread = threading.Thread(target=_follow, args=(board, playing, monitor), name='youtube-seek-preview')
    thread.daemon = True
    thread.start()
    return thread


def _at_play_time(seconds):
    played = seconds_of(xbmc.getInfoLabel('Player.Time'))
    return played is not None and abs(seconds - played) <= 1


def _follow(board, playing, monitor=None):
    monitor = monitor or xbmc.Monitor()
    shown = None
    try:
        while playing():
            sought = None
            if xbmc.getCondVisibility('Player.Seeking'):
                sought = seconds_of(xbmc.getInfoLabel('Player.SeekTime'))
                if shown is not None and sought is not None and _at_play_time(sought):
                    # Once Kodi carries the seek out, it names the time played until the seek lands: keep the
                    # frame sought rather than flick back to the time it leaves. (A seek back to the time played
                    # keeps the frame before it, a step away.)
                    sought = shown
            if sought != shown:
                if sought is None:
                    clear()
                else:
                    show(board, sought)
                shown = sought
            if monitor.waitForAbort(POLL):
                break
    except Exception as exc:  # a preview must never take the service down
        kodi.log_error('seek preview stopped: %s' % exc)
    finally:
        clear()
