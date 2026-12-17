# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Report playback to YouTube so watched videos land in the signed-in account's history and keep
their progress. The streams come from anonymous player requests, whose stats URLs YouTube doesn't
tie to the account, so the service asks the TV client's player for the account's own stats URLs
and pings them while the video plays."""
import json
import threading
import time
import urllib.parse

import xbmc
import xbmcgui

from . import auth, http, innertube, kodi, pages

PROPERTY = 'youtube.tracking'
INTERVAL = 30
DETAIL_LIMIT = 800  # characters of a refusal's playability status to log


def tracking_info(player_resp, ua):
    """The stats URLs to report a playback with, or None when YouTube gave none."""
    tracking = (player_resp or {}).get('playbackTracking', {})
    playback = tracking.get('videostatsPlaybackUrl', {}).get('baseUrl')
    watchtime = tracking.get('videostatsWatchtimeUrl', {}).get('baseUrl')
    if not playback or not watchtime:
        return None
    try:
        length = int(player_resp.get('videoDetails', {}).get('lengthSeconds') or 0)
    except ValueError:
        length = 0
    return {'playback': playback, 'watchtime': watchtime, 'ua': ua, 'length': length}


def stats_url(base, params):
    parts = urllib.parse.urlsplit(base)
    query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
    query.update({k: str(v) for k, v in params.items()})
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


class Session:
    """One playback of one video: a playback ping at the start, watch-time segments after."""

    def __init__(self, info, send=None):
        self.info = info
        self.cpn = innertube.new_cpn()
        self.started = time.time()
        self.last_report = self.started
        self.position = 0.0
        self.segment_start = 0.0
        self.send = send or _send

    def _params(self, position, **extra):
        params = {'ver': 2, 'cpn': self.cpn, 'cmt': '%.3f' % position,
                  'rt': '%.3f' % (time.time() - self.started), 'el': 'detailpage'}
        if self.info.get('length'):
            params['len'] = self.info['length']
        params.update(extra)
        return params

    def start(self, position):
        self.position = self.segment_start = position
        self.send(stats_url(self.info['playback'], self._params(position)), self.info['ua'])

    def update(self, position, state='playing', final=False, force=False):
        """Called every few seconds while playing; reports a segment every INTERVAL seconds."""
        if position is not None:
            self.position = position
        if not force and time.time() - self.last_report < INTERVAL:
            return
        extra = {'st': '%.3f' % self.segment_start, 'et': '%.3f' % self.position, 'state': state}
        if final:
            extra['final'] = 1
        self.send(stats_url(self.info['watchtime'], self._params(self.position, **extra)), self.info['ua'])
        self.last_report = time.time()
        self.segment_start = self.position

    def seeked(self, position):
        """Close the segment before the jump, so it doesn't count the skipped part as watched."""
        self.update(None, force=True)
        self.position = self.segment_start = position


def _send(url, ua):
    def run():
        try:
            token = auth.access_token()
        except auth.AuthError:
            token = None
        if not token:
            return
        headers = {'User-Agent': ua, 'Authorization': 'Bearer ' + token}
        try:
            http.request(url, headers=headers, timeout=10, priority=http.BACKGROUND)
        except http.HTTPError as exc:
            kodi.log('history report failed: %s' % exc)
    thread = threading.Thread(target=run, name='youtube-history')
    thread.daemon = True
    thread.start()


def publish(video_id, path, report=True, watch_later=False):
    """From the plugin: tell the service which video it is about to play, whether to report it to
    history, and whether to take it off Watch later once watched (watchlater.how: played from Watch later,
    or to be looked up there first). The service also follows it to ask for a rating once it stops."""
    xbmcgui.Window(10000).setProperty(PROPERTY, json.dumps({'video_id': video_id, 'path': path,
                                                            'report': report, 'watch_later': watch_later}))


def _account_stats(video_id):
    tube = innertube.InnerTube(priority=http.BACKGROUND)
    resp = tube.player_tracking(video_id)
    info = tracking_info(resp, innertube.TV_HISTORY['ua'])  # report as the client that got the addresses
    if info is None:
        kodi.log('no history stats for %s: the TV player gave %s, asked as %s (%s-%s); playabilityStatus: %s'
                 % (video_id, refusal(resp), innertube.TV_HISTORY['key'], tube.hl, tube.gl, refusal_detail(resp)))
    return info


def refusal(player_resp):
    """Why a player response came without stats URLs: its playability status and YouTube's reason. The
    stats URLs carry the account (in their vm parameter), so no other response can stand in for them."""
    status = (player_resp or {}).get('playabilityStatus', {})
    return '%s (%s)' % (status.get('status'), innertube.unplayable_reason(status))


def refusal_detail(player_resp):
    """The refusal's playability status as sent, cut short. Its reason is worded in the viewer's language,
    so it's the error tag in here that reports from different languages can be compared by."""
    status = (player_resp or {}).get('playabilityStatus', {})
    return json.dumps(status, separators=(',', ':'))[:DETAIL_LIMIT]


class Progress:
    """How far the claimed video got, to tell once it stops whether it was watched."""

    def __init__(self, length=0.0, position=None):
        self.length = length or 0.0
        self.position = position or 0.0
        self.ended = False  # played to the end

    def at(self, position):
        if position is not None:
            self.position = position

    def watched(self):
        """Played to the end, or past the watched percentage (as listings mark videos watched)."""
        if self.ended:
            return True
        return bool(self.length) and self.position * 100.0 / self.length >= pages.watched_threshold()


class Tracker(xbmc.Player):
    """Lives in the service; watches Kodi's player for videos the plugin started."""

    def __init__(self, stats=None, stopped=None, watched=None, ended=None):
        xbmc.Player.__init__(self)
        self.session = None
        self.paused = False
        self.playing = None  # the claimed playback, so a late answer for an old one is dropped
        self.sought = None  # where a seek led while the claimed playback's report was being set up
        self.stats = stats or _account_stats
        self.stopped = stopped  # stopped(video_id) once a claimed video stops (see rating.after_playback)
        # watched(video_id, watch_later) once a claimed video published with watch_later stops watched,
        # with that value (see watchlater.after_watching)
        self.watched = watched
        self.ended = ended  # ended(video_id) once a claimed video plays to the end (see related.after_ending)
        self.progress = Progress()

    def _claim(self):
        window = xbmcgui.Window(10000)
        raw = window.getProperty(PROPERTY)
        window.clearProperty(PROPERTY)
        if not raw:
            return None
        info = json.loads(raw)
        # Only the video the plugin just resolved, not whatever else Kodi plays next.
        return info if self._is_playing(info) else None

    def _is_playing(self, info):
        """Whether the player's file is this claimed video's."""
        try:
            playing = self.getPlayingFile()
        except RuntimeError:
            return False
        return playing == info['path'] or info['video_id'] in playing

    def _time(self):
        try:
            return self.getTime()
        except RuntimeError:
            return None

    def _total_time(self):
        try:
            return self.getTotalTime()
        except RuntimeError:
            return 0.0

    def onAVStarted(self):  # noqa: N802 (Kodi API)
        claimed = self._claim()
        if not claimed and self.playing and self._is_playing(self.playing):
            # Kodi starts the streams of the same video again (a seek near the start, a skipped segment):
            # it is still playing, so it hasn't stopped and keeps its report.
            return
        # Moving on to the next video of a playlist may not end the last one first.
        self._end_claimed()
        self.paused = False
        self.playing = claimed
        self.sought = None
        self.progress = Progress(self._total_time(), self._time())
        if claimed and claimed.get('report', True):
            thread = threading.Thread(target=self._begin, args=(claimed, self._time() or 0.0),
                                      name='youtube-history')
            thread.daemon = True
            thread.start()

    def _begin(self, claimed, position):
        try:
            info = self.stats(claimed['video_id'])
        except (innertube.InnerTubeError, http.HTTPError) as exc:
            kodi.log('no history stats for %s: %s' % (claimed['video_id'], exc))
            return
        if not info or self.playing is not claimed:
            return
        kodi.log('reporting %s to history' % claimed['video_id'])
        session = Session(info)
        # A seek meanwhile (to the start time or the resume point, see playback.StartAt) is where it starts:
        # what the seek skipped wasn't watched.
        session.start(position if self.sought is None else self.sought)
        self.session = session

    def onPlayBackSeek(self, time_ms, offset_ms):  # noqa: N802
        if self.session:
            self.session.seeked(time_ms / 1000.0)
        elif self.playing:
            self.sought = time_ms / 1000.0

    def onPlayBackPaused(self):  # noqa: N802
        self.paused = True
        if self.session:
            self.session.update(self._time(), state='paused', force=True)

    def onPlayBackResumed(self):  # noqa: N802
        self.paused = False

    def onPlayBackStopped(self):  # noqa: N802
        self._end_claimed()

    def onPlayBackEnded(self):  # noqa: N802
        claimed = self.playing
        self.progress.ended = True
        self._end_claimed()
        if claimed and self.ended:
            self.ended(claimed['video_id'])

    def onPlayBackError(self):  # noqa: N802
        self.finish()

    def _end_claimed(self):
        """Close the report of the video that was playing and tell the listener it stopped."""
        claimed = self.playing
        self.finish()
        if claimed and self.stopped:
            self.stopped(claimed['video_id'])
        if claimed and claimed.get('watch_later') and self.watched and self.progress.watched():
            self.watched(claimed['video_id'], claimed['watch_later'])

    def tick(self):
        if self.playing and not self.paused and self.isPlaying():
            position = self._time()
            self.progress.at(position)
            if self.session:
                self.session.update(position)

    def finish(self):
        self.playing = None
        if self.session:
            self.session.update(None, state='paused', final=True, force=True)
            self.session = None
