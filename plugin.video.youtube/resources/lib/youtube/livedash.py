# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Live streams as DASH, with the last hours to rewind (the Live streams setting's second choice).

YouTube's live HLS from the Android client, which carries the sound in its video segments, lists only its last
30 seconds, so a live stream can't be rewound and Play from start barely goes back. The Android client's own DASH
manifest keeps 4 hours, but inputstream.adaptive 21 crashes Kodi opening it (its segment times sit on the Period,
apart from each stream, and no stream names an initialization segment).

So the manifest is built here: each stream a SegmentTemplate whose $Number$ is YouTube's segment number
(&sq=N on the format's address), 5 seconds a segment, on a clock. Every segment starts with its own ftyp and moov,
so none is needed apart. The newest segment's number comes from the stream's small HLS playlist
(#EXT-X-MEDIA-SEQUENCE and its count), and the clock is set so that segment ends now. Probed on 2026-12-13 on a
Vero V: live edge, an hour back and Play from start all played, 1080p with sound.

The segments are listed in a SegmentTimeline, from the window's first to the one ending now, and
inputstream.adaptive reads the manifest again every UPDATE seconds, so a stream younger than the window keeps its
start in reach as it goes on (#1741). With only a segment duration, inputstream.adaptive 21 works the list out from
the time it first opened the manifest, so the window stayed as long as the stream was old then, and slid: the start
fell out of reach and the seek bar's end stood still. Probed on 2026-12-20 on a Vero V: a stream made to look 10
minutes old grew to 13 in 150 seconds and went back to its start, with no misaligned updates; one over 4 hours old
kept its 4 hours.

The service serves the manifest (/live/<video id>.mpd) from what's kept here, and asks the Android client again
for the formats' addresses before they run out (they last about 6 hours)."""
import json
import os
import re
import time
from xml.sax.saxutils import escape

from . import http, kodi

SETTING = 'live_playback'
HLS, DASH, SABR = 0, 1, 2  # the setting's choices: YouTube's HLS, this, or inputstream.sabr (see sabr.py)
CLIENT = 'android'
PATH = '/live/'  # the service's address for a live stream's manifest, + the video id + .mpd
MAX_WINDOW = 4 * 3600  # what YouTube's own live DASH keeps
SEGMENT = 5  # seconds, when a format doesn't say
REFRESH = 3 * 3600  # ask for new addresses after this long
UPDATE = 10  # how often inputstream.adaptive reads the manifest again, for the segments since
MIME = re.compile(r'^(video|audio)/mp4; codecs="([^"]+)"')


def wanted():
    """Whether the Live streams setting asks for DASH."""
    return kodi.setting_int(SETTING) == DASH


def formats(resp):
    """The live stream's MP4 formats with addresses, as kept: [{'itag', 'kind', 'codecs', 'bitrate', 'url',
    'width', 'height', 'fps'}]."""
    kept = []
    for fmt in resp.get('streamingData', {}).get('adaptiveFormats', []):
        match = MIME.match(fmt.get('mimeType') or '')
        if match and fmt.get('url'):
            kept.append({'itag': fmt['itag'], 'kind': match.group(1), 'codecs': match.group(2),
                         'bitrate': fmt.get('bitrate') or 0, 'url': fmt['url'], 'width': fmt.get('width'),
                         'height': fmt.get('height'), 'fps': fmt.get('fps')})
    return kept


def segment_seconds(resp):
    """How long each of the stream's segments is."""
    durations = [f.get('targetDurationSec') for f in resp.get('streamingData', {}).get('adaptiveFormats', [])]
    return next((d for d in durations if d), SEGMENT)


def window_seconds(resp, segment):
    """How far back the manifest reaches: what YouTube keeps, at most MAX_WINDOW, in whole segments."""
    kept = [f.get('maxDvrDurationSec') for f in resp.get('streamingData', {}).get('adaptiveFormats', [])]
    seconds = min([k for k in kept if k] + [MAX_WINDOW])
    return seconds // segment * segment


def newest_segment(variant):
    """The newest segment's number from a live HLS variant playlist; None if it names none."""
    sequence = re.search(r'#EXT-X-MEDIA-SEQUENCE:(\d+)', variant)
    count = variant.count('#EXTINF')
    return int(sequence.group(1)) + count - 1 if sequence and count else None


def first_variant(master):
    """The first variant's address in an HLS master playlist, '' with none."""
    return next((line for line in master.splitlines() if line.startswith('http')), '')


def read_newest(hls_url, ua):
    """The newest segment's number of a live stream, read from its HLS playlists; None when they can't be read."""
    if not isinstance(hls_url, str) or not http.allowed(hls_url):
        return None
    try:
        master = http.request(hls_url, headers={'User-Agent': ua})[1].decode('utf-8', 'replace')
        variant_url = first_variant(master)
        if not variant_url or not http.allowed(variant_url):
            return None
        variant = http.request(variant_url, headers={'User-Agent': ua})[1].decode('utf-8', 'replace')
    except http.HTTPError as exc:
        kodi.log('live DASH: no HLS playlist to read the newest segment from (%s)' % exc)
        return None
    return newest_segment(variant)


def state_for(resp, newest, now):
    """What the service builds the manifest from: the formats, and the clock that puts segment `newest`'s end at
    `now`. Segment `first` starts at `start` (seconds since the epoch), each `segment` seconds long. A stream
    younger than the window reaches back to its first segment, 0: numbers below it don't exist, and a manifest
    starting there would have Kodi ask for segments far ahead of the live edge."""
    segment = segment_seconds(resp)
    kept_back = window_seconds(resp, segment)
    window = min(kept_back, (newest + 1) * segment)
    first = newest - window // segment + 1
    return {'formats': formats(resp), 'first': first, 'start': now - (newest - first + 1) * segment,
            'segment': segment, 'window': window, 'max_window': kept_back, 'fetched': now}


def listed(state, now):
    """The segments the manifest lists at `now`: (the first one's number, how many segments after `first` it
    is, how many are listed). Those ended by now, the oldest dropped once they're more than the window YouTube
    keeps."""
    segment = state['segment']
    ended = max(1, int(now - state['start']) // segment)
    dropped = max(0, ended - state.get('max_window', MAX_WINDOW) // segment)
    return state['first'] + dropped, dropped, ended - dropped


def manifest(state, now):
    """The live DASH manifest for kept `state` (see state_for)."""
    streams = {'video': [], 'audio': []}
    number, dropped, count = listed(state, now)
    for fmt in state['formats']:
        streams[fmt['kind']].append(_representation(fmt, number, dropped * state['segment'], count,
                                                    state['segment']))
    stamp = lambda seconds: time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(seconds))  # noqa: E731
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" profiles="urn:mpeg:dash:profile:isoff-live:2011" '
            'type="dynamic" availabilityStartTime="%s" publishTime="%s" timeShiftBufferDepth="PT%dS" '
            'minimumUpdatePeriod="PT%dS" minBufferTime="PT%dS">\n'
            '<Period id="0" start="PT0S">\n'
            '<AdaptationSet id="0" mimeType="video/mp4" segmentAlignment="true">%s</AdaptationSet>\n'
            '<AdaptationSet id="1" mimeType="audio/mp4" segmentAlignment="true">%s</AdaptationSet>\n'
            '</Period>\n</MPD>\n' % (stamp(state['start']), stamp(now), count * state['segment'], UPDATE,
                                     2 * state['segment'], ''.join(streams['video']), ''.join(streams['audio'])))


def _representation(fmt, number, start, count, segment):
    """A stream's Representation: `count` segments of `segment` seconds, the first numbered `number` and starting
    `start` seconds into the period."""
    itag = int(fmt['itag'])
    bitrate = int(fmt['bitrate'])
    if fmt['kind'] == 'video':
        extra = ' width="%d" height="%d" frameRate="%d"' % (
            int(fmt['width'] or 0), int(fmt['height'] or 0), int(fmt['fps'] or 30))
    else:
        extra = ''
    return ('\n<Representation id="%d" codecs="%s" bandwidth="%d"%s>'
            '<SegmentTemplate media="%s" startNumber="%d" timescale="1"><SegmentTimeline>'
            '<S t="%d" d="%d" r="%d"/></SegmentTimeline></SegmentTemplate></Representation>'
            % (itag, escape(fmt['codecs'], {'"': '&quot;'}), bitrate, extra,
               escape(fmt['url'] + '&sq=$Number$', {'"': '&quot;'}), number, start, segment, count - 1))


def _state_file(video_id):
    return kodi.temp_file('live_%s.json' % video_id)


def keep(video_id, state):
    path = _state_file(video_id)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(path, flags, 0o600)
    if hasattr(os, 'fchmod'):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump(state, handle)


def kept(video_id):
    """The kept state for a live stream, None when there is none."""
    try:
        with open(_state_file(video_id), encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def address(port, video_id):
    return 'http://127.0.0.1:%s%s%s.mpd' % (port, PATH, video_id)


def prepare(video_id, resp, ua, port, now=None):
    """Keep what the service needs to serve this live stream's manifest and return its address; None when the
    Android client's response has no MP4 formats or its newest segment can't be read (then HLS plays)."""
    hls_url = resp.get('streamingData', {}).get('hlsManifestUrl')
    if not formats(resp) or not hls_url:
        kodi.log('live DASH: no formats for %s' % video_id)
        return None
    newest = read_newest(hls_url, ua)
    if newest is None:
        return None
    state = state_for(resp, newest, time.time() if now is None else now)
    keep(video_id, state)
    kodi.log('live DASH: %s from segment %d, %d s back' % (video_id, newest, state['window']))
    return address(port, video_id)


def refreshed(state, resp, now):
    """`state` with the formats of a newer response, the clock unchanged."""
    fresh = formats(resp or {})
    return dict(state, formats=fresh, fetched=now) if fresh else state


def serve(video_id, ask, now=None):
    """The manifest the service sends for a live stream, None when nothing is kept for it. When the kept
    addresses are REFRESH old, `ask(video_id)` (the Android client's player response, or None) renews them."""
    state = kept(video_id)
    if state is None:
        return None
    now = time.time() if now is None else now
    if now - state['fetched'] >= REFRESH:
        state = refreshed(state, ask(video_id), now)
        keep(video_id, state)
    return manifest(state, now)
