# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Background service: a localhost HTTP server that hands generated DASH manifests to
InputStream Adaptive (ISA only downloads manifests over HTTP, not from local paths), and the home of
the request broker every request to Google goes through (listings reach it via POST /fetch)."""
import json
import os
import re
import shutil
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

import xbmc
import xbmcaddon
import xbmcgui

from . import (
    allsubs,
    art,
    autoplay,
    broker,
    clips,
    history,
    http,
    kodi,
    livedash,
    localfeed,
    migrate,
    overlay,
    pages,
    playback,
    proxy,
    rating,
    related,
    relay,
    sabr,
    sponsorblock,
    watchlater,
    widescreen,
)
from .innertube import InnerTube, InnerTubeError, unplayable_reason

PORT_PROPERTY = http.PORT_PROPERTY
# Default port: not 50152, the default of earlier plugin.video.youtube versions, and above Linux's ephemeral
# range (32768-60999), so outgoing connections never hold it. The service_port setting overrides it; 0 means
# any free port.
DEFAULT_PORT = 61152
FALLBACK_STEPS = 2  # also try the next ports before taking any free one
MANIFEST = re.compile(r'^/mpd/([A-Za-z0-9_-]{11})\.mpd$')
HLS_PLAYLIST = re.compile(r'^/hls/([A-Za-z0-9_-]{11})\.m3u8$')
# Files written for the player: (path pattern, file name for the video id, content type)
SERVED = ((MANIFEST, '%s.mpd', 'application/dash+xml'),
          (HLS_PLAYLIST, '%s.m3u8', 'application/vnd.apple.mpegurl'))
# A caption track: /sub/<video id>/<index>[.<language>].<format>; the language is only for Kodi, which reads
# an external subtitle's language from its name (SABR playback hands them over as files).
SUBTITLE = re.compile(r'^/sub/([A-Za-z0-9_-]{11})/(\d+)(?:\.[\w-]+)?\.(vtt|ttml)$')
AVATAR = re.compile(r'^%s(UC[\w-]{22})$' % art.AVATAR_PATH)
WIDESCREEN = re.compile(r'^%s([\w-]{11})$' % widescreen.PATH)
LIVE_MANIFEST = re.compile(r'^%s([\w-]{11})\.mpd$' % livedash.PATH)
SABR_RELOAD = re.compile(r'^%s([\w-]{11})/(\w+)$' % sabr.PATH)
# Per subtitle format: (Content-Type, how a real track starts, the empty track sent instead of an error).
SUBTITLE_REPLIES = {
    'vtt': ('text/vtt; charset=utf-8', (b'WEBVTT',), b'WEBVTT\n\n'),
    'ttml': ('application/ttml+xml; charset=utf-8', (b'<?xml', b'<tt'),
             b'<?xml version="1.0" encoding="utf-8"?><tt xmlns="http://www.w3.org/ns/ttml"><body/></tt>'),
}
# The cue settings of auto-generated WebVTT, which put the text at the left edge in Kodi.
AUTO_CUE_SETTINGS = re.compile(rb'^([\d:.]+ --> [\d:.]+)(?: (?:align:start|position:0%|position:63%|line:0%))+',
                               re.MULTILINE)
TEMP_MAX_AGE = 6 * 3600  # manifests and subtitle lists outlive any playback by far


class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _Handler(BaseHTTPRequestHandler):
    broker = None

    def do_POST(self):  # noqa: N802 (http.server API)
        if self.path != '/fetch' or self.broker is None:
            self.send_error(404)
            return
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        headers, body = http.serve_envelope(raw, self.broker)
        self.send_response(200)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (http.server API)
        if self.path.startswith(relay.PREFIX):
            relay.serve(self)
            return
        path = self.path.split('?')[0]
        sub = SUBTITLE.match(path)
        if sub:
            self._reply(_subtitle(sub.group(1), int(sub.group(2)), sub.group(3)), SUBTITLE_REPLIES[sub.group(3)][0])
            return
        avatar = AVATAR.match(path)
        if avatar:
            self._redirect_to_avatar(avatar.group(1))
            return
        reload = SABR_RELOAD.match(path)
        if reload:
            self._reply_sabr_reload(reload.group(1), reload.group(2))
            return
        wide = WIDESCREEN.match(path)
        if wide:
            self._redirect_to_image(widescreen.picture(wide.group(1)))
            return
        live = LIVE_MANIFEST.match(path)
        if live:
            self._reply_live_manifest(live.group(1))
            return
        for pattern, name, content_type in SERVED:
            match = pattern.match(path)
            if match:
                self._reply_file(os.path.join(kodi.TEMP_DIR, name % match.group(1)), content_type)
                return
        self.send_error(404)

    def do_HEAD(self):  # noqa: N802 (http.server API)
        if self.path.startswith(relay.PREFIX):
            relay.serve(self, 'HEAD')
            return
        self.send_error(404)

    def _redirect_to_avatar(self, channel_id):
        """Send Kodi on to a channel's avatar, looked up now if it isn't known (see art.avatar_address)."""
        try:
            address = art.Banners().look_up_avatar(channel_id)
        except (InnerTubeError, http.HTTPError) as exc:
            kodi.log('no avatar for %s: %s' % (channel_id, exc))
            self.send_error(503)
            return
        if not address:
            self.send_error(404)
            return
        self._redirect_to_image(address)

    def _redirect_to_image(self, address):
        """Send Kodi on to a picture on YouTube's image hosts, through the relay when there's a proxy."""
        if not isinstance(address, str):
            self.send_error(502)
            return
        if address.startswith('//'):
            address = 'https:' + address
        if not relay._is_image(address):
            self.send_error(502)
            return
        if proxy.configured():
            address = relay.image(address, self.server.server_address[1])
        if '\r' in address or '\n' in address:
            self.send_error(502)
            return
        self.send_response(302)
        self.send_header('Location', address)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _reply_file(self, path, content_type):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        with open(path, 'rb') as handle:
            self._reply(handle.read(), content_type)

    def _reply_sabr_reload(self, video_id, client_key):
        """A fresh SABR address for inputstream.sabr (see sabr.py), from the client that gave the first."""
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        kodi.log('SABR reload for %s (%s)' % (video_id, query.get('reason', ['?'])[0]))
        token = query.get('token', [None])[0]
        reply = _reload_reply(video_id, client_key, token)
        if reply is None and token:
            # YouTube has refused a reload that carried its own token while the same request without one got a
            # SABR address (inputstream.SABR#7, 2026-12-20): a fresh player response is still a way on.
            kodi.log('SABR reload for %s: asking again without the server\'s token' % video_id)
            reply = _reload_reply(video_id, client_key, None)
        if reply is None:
            self.send_error(502)
            return
        self._reply(reply.encode('utf-8'), 'application/x-www-form-urlencoded')

    def _reply_live_manifest(self, video_id):
        """A live stream's DASH manifest, built from what the play route kept (see livedash)."""
        manifest = livedash.serve(video_id, _live_formats)
        if manifest is None:
            self.send_error(404)
            return
        self._reply(manifest.encode('utf-8'), 'application/dash+xml')

    def _reply(self, body, content_type):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        kodi.log('httpd: ' + fmt % args)


def _reload_reply(video_id, client_key, token):
    """The reply to a SABR reload from a fresh player response, with the server's reload token when given; None,
    logged, when the request fails or the response has no SABR address."""
    try:
        resp = InnerTube().player_reload(video_id, client_key, token)
    except (InnerTubeError, http.HTTPError) as exc:
        kodi.log('SABR reload for %s failed: %s' % (video_id, exc))
        return None
    reply = sabr.reload_reply(resp) if resp else None
    if reply is None and resp:
        _log_reload_refusal(video_id, resp)
    return reply


def _log_reload_refusal(video_id, resp):
    """Log YouTube's reason a player response for a SABR reload has no SABR address."""
    status = resp.get('playabilityStatus', {})
    kodi.log('SABR reload for %s has no SABR address: %s (%s)'
             % (video_id, status.get('status'), unplayable_reason(status)))


def _live_formats(video_id):
    """A live stream's player response from the client livedash builds from, for new addresses; None if refused."""
    try:
        return InnerTube().player_as(video_id, livedash.CLIENT)[0]
    except (InnerTubeError, http.HTTPError) as exc:
        kodi.log('live DASH: no new addresses for %s: %s' % (video_id, exc))
        return None


def _subtitle(video_id, index, fmt='vtt'):
    """Fetch one caption track from YouTube; retry a rate limit once, else return an empty track."""
    _, starts, empty = SUBTITLE_REPLIES[fmt]
    try:
        with open(os.path.join(kodi.TEMP_DIR, '%s.subs.json' % video_id), encoding='utf-8') as handle:
            info = json.load(handle)
    except (OSError, ValueError):
        info = {}
    if not isinstance(info, dict):
        info = {}
    urls = info.get('urls', [])
    if not isinstance(urls, list) or index < 0 or index >= len(urls):
        return empty
    sub_url = urls[index]
    if not isinstance(sub_url, str) or not http.allowed(sub_url):
        return empty
    for attempt in range(2):
        try:
            _, body = http.request(sub_url, headers={'User-Agent': info.get('ua', '')}, timeout=15)
            if not body.lstrip().startswith(starts):
                return empty
            if fmt == 'vtt' and 'kind=asr' in sub_url:  # also a translation of an auto-generated track
                body = AUTO_CUE_SETTINGS.sub(rb'\1', body)
            return body
        except http.HTTPError as exc:
            kodi.log('subtitle %s/%d: HTTP %s' % (video_id, index, exc.status))
            if exc.status != 429 or attempt:
                break
            time.sleep(1.5)
        except (OSError, ValueError) as exc:
            kodi.log('subtitle %s/%d: %s' % (video_id, index, exc))
            break
    return empty


def wanted_port():
    """The port the user asked for: the setting, read fresh (it can change while the service runs)."""
    try:
        port = xbmcaddon.Addon(kodi.ADDON_ID).getSettingInt('service_port')
    except (RuntimeError, TypeError):
        port = DEFAULT_PORT
    if port != 0 and not 1024 <= port <= 65535:
        # Ports below 1024 need root, which Kodi doesn't have.
        kodi.log('service port %s is not usable, using %d' % (port, DEFAULT_PORT))
        port = DEFAULT_PORT
    return port


def candidate_ports(port):
    if port == 0:
        return (0,)
    return tuple(p for p in range(port, port + FALLBACK_STEPS + 1) if p <= 65535) + (0,)


def _start_server(ports):
    for port in ports:
        try:
            return _Server(('127.0.0.1', port), _Handler)
        except OSError as exc:  # EADDRINUSE: another service instance, or another program, has it
            kodi.log('port %d unavailable: %s' % (port, exc))
    return None


class Httpd:
    """The running server, the port it was asked for, and the switch to another port."""

    def __init__(self, window):
        self.window = window
        self.server = None
        self.wanted = None

    @property
    def port(self):
        return self.server.server_address[1] if self.server else None

    def start(self, wanted):
        """Start on `wanted` (or a fallback) and publish the port. Returns False when no port worked;
        any server already running keeps serving then."""
        server = _start_server(candidate_ports(wanted))
        if server is None:
            return False
        threading.Thread(target=server.serve_forever, name='youtube-httpd', daemon=True).start()
        old, self.server, self.wanted = self.server, server, wanted
        # Publish the new port before closing the old server, so no request finds neither.
        self.window.setProperty(PORT_PROPERTY, str(self.port))
        kodi.log('manifest server on 127.0.0.1:%d' % self.port)
        if wanted and self.port != wanted:
            # Kodi loads strings at startup, so right after an update a new one can still be empty.
            message = kodi.formatted(30146, wanted, self.port)
            xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), message, xbmcgui.NOTIFICATION_WARNING, 6000)
        if old is not None:
            self._close(old)
        return True

    def follow_setting(self):
        wanted = wanted_port()
        if wanted == self.wanted:
            return
        if wanted and wanted == self.port:  # already on it (it was a fallback before)
            self.wanted = wanted
            return
        kodi.log('service port changed to %d' % wanted)
        if not self.start(wanted):
            kodi.log_error('could not move the manifest server to port %d' % wanted)

    def stop(self):
        if self.server is None:
            return
        # A service from a newer copy of the add-on (an update or re-enable) can start before this one
        # exits; it then took the next free port and published that. Only withdraw our own port.
        if self.window.getProperty(PORT_PROPERTY) == str(self.port):
            self.window.clearProperty(PORT_PROPERTY)
        self._close(self.server)
        self.server = None

    @staticmethod
    def _close(server):
        server.shutdown()
        server.server_close()  # closes the listening socket too, so the port is free straight away


class _Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.settings_changed = False

    def onSettingsChanged(self):  # noqa: N802 (Kodi API name)
        self.settings_changed = True


def _video_started(video_id):
    """One of the add-on's videos started: show its rating to skins, and queue what auto-play plays after it."""
    rating.publish_current(video_id)
    autoplay.queue_after(video_id)


def _video_ended(video_id):
    """One of the add-on's videos played to its end: auto-play goes on to the next, else its related videos show
    (each when its setting is on)."""
    if autoplay.wanted():
        autoplay.after_ending(video_id)
    else:
        related.after_ending(video_id)


def _cleanup():
    kodi.prune_dir(kodi.TEMP_DIR, TEMP_MAX_AGE)


def _refresh_local_feed(refresher):
    """Read the most due local subscription's feed (see localfeed.Refresher); a failure is logged, never stops the
    service."""
    try:
        refresher.tick()
    except (OSError, ValueError) as exc:
        kodi.log_error('could not keep the local subscriptions feed: %s' % exc)


def _apply_overlay_keymap():
    """The overlay_button setting's keymap (see overlay.apply_keymap); a failure is logged, never stops the service."""
    try:
        overlay.apply_keymap()
    except OSError as exc:
        kodi.log_error('could not write the player overlay keymap: %s' % exc)


def run():
    migrate.run()
    window = xbmcgui.Window(10000)
    requests = broker.Broker(http.send)
    http.install_broker(requests)
    _Handler.broker = requests
    httpd = Httpd(window)
    if not httpd.start(wanted_port()):
        kodi.log_error('could not start manifest server')
        requests.stop()
        return
    monitor = _Monitor()
    # Older versions kept these files in the add-on profile; remove that folder.
    shutil.rmtree(kodi.LEGACY_TEMP_DIR, ignore_errors=True)
    _cleanup()
    tracker = history.Tracker(stopped=rating.after_playback, watched=watchlater.after_watching, ended=_video_ended)
    backfill = art.Backfill()
    feeds = pages.Pages()
    local_feed = localfeed.Refresher(lambda: allsubs.followed(feeds))
    start_at = playback.StartAt()  # noqa: F841 (Kodi calls it while it exists)
    fullscreen = playback.Fullscreen()  # noqa: F841 (Kodi calls it while it exists)
    subtitles_on = playback.SubtitlesOn()  # noqa: F841 (Kodi calls it while it exists)
    now_playing = overlay.NowPlaying(started=_video_started)  # noqa: F841 (Kodi calls it while it exists)
    skipper = sponsorblock.Skipper()  # noqa: F841 (Kodi calls it while it exists)
    clip_end = clips.ClipEnd()  # noqa: F841 (Kodi calls it while it exists)
    _apply_overlay_keymap()
    last_cleanup = time.time()
    while not monitor.waitForAbort(5):
        if monitor.settings_changed:
            monitor.settings_changed = False
            kodi.refresh()
            try:
                httpd.follow_setting()
            except Exception as exc:  # a failed switch must never stop the service
                kodi.log_error('could not apply the service port setting: %s' % exc)
            _apply_overlay_keymap()
        tracker.tick()
        backfill.tick()
        _refresh_local_feed(local_feed)
        if time.time() - last_cleanup > 1800:
            _cleanup()
            last_cleanup = time.time()
    tracker.finish()
    httpd.stop()
    relay.close_pool()
    requests.stop()
