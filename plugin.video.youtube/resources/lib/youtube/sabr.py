# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Experimental playback through inputstream.sabr, which plays YouTube's SABR (server ABR) streams.

A player response carries a SABR address (streamingData.serverAbrStreamingUrl) beside its direct format
addresses. With the sabr_playback setting on and inputstream.sabr installed, a video plays from that
address: the ListItem names the formats inputstream.sabr may choose among, by the same settings that build
the DASH manifest (Maximum quality, Video codec, HDR, Audio formats, Surround), and it picks the quality as
it plays. Audio only, Choose quality and external players keep to the DASH and HLS paths.

SABR plays from the Android client's response, also when another client's is in hand (Android is asked first, see
innertube.PLAYER_CLIENTS): YouTube asks the visionOS client's SABR stream for a PO token half a minute in, and the
Android client's for none (see router.SABR_CLIENT and router.Plugin._sabr_response).

Live streams play through it when the Live streams setting picks inputstream.sabr (not by the sabr_playback
setting): YouTube's live HLS stops at 1080p H.264, while SABR carries the VP9 formats, 1440p and up where the
stream has them, which the Android client's live formats include. A live stream plays at one quality, the
best the settings allow (see best_video), as its HLS plays at a fixed resolution: at the live edge YouTube sends
each segment as it's made, which says nothing of the connection's speed, so inputstream.sabr adapting a live
stream stayed on its first format, or dropped to a lower one on a reply that had waited for the encoder. Play
from start keeps to inputstream.adaptive: inputstream.sabr starts a live stream at its live edge.

Of a video or live stream in HDR, YouTube sends the app clients only the HDR formats over SABR: asked for another, it
answers sabr.no_video_selected, or asks for a reload (seen 2026-12-25 on 6 of 7, HDR10 and HLG). So only those are
offered (see hdr_videos), and with HDR off, or in a codec HDR doesn't come in, inputstream.adaptive plays it. The
signed-in TV player's other formats do play.

A SABR address expires a few hours after its player response, and YouTube can ask for a fresh one at any
time: inputstream.sabr then GETs the service's /sabr/<video id>/<client> (see reload_address), which asks
the same client again and answers with the new address (see reload_reply).

When the app clients refuse a video, a signed-in viewer's video can still play from the TV player, whose
streams are SABR only and whose addresses carry n; inputstream.sabr 21.1.0 and later solve it, given the TV
player script's address (player_url; see solves_n and router.Plugin._tv_fallback). That needs only
inputstream.sabr installed, not the sabr_playback setting: it plays what wouldn't play at all."""
import re
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui

from . import mpd

ADDON_ID = 'inputstream.sabr'
SETTING = 'sabr_playback'
SOLVES_N_SINCE = (21, 1, 0)  # the first inputstream.sabr to take player_url
PATH = '/sabr/'  # the service's reload address, + <video id>/<client key>
# YouTube's ultra-low formats (144p video, ~30 kbit/s audio): listed in adaptiveFormats, but a SABR request
# selecting one is refused.
NOT_OVER_SABR = {597, 598, 599, 600}
START_HEIGHT = 720  # playback starts at the tallest format up to this; inputstream.sabr adapts from there


def installed():
    """inputstream.sabr is installed and enabled."""
    return bool(xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % ADDON_ID))


def version_tuple(version):
    """'21.1.0' (or '21.1.0~beta1') as (21, 1, 0); () when it isn't a version."""
    numbers = re.match(r'\d+(?:\.\d+)*', version or '')
    return tuple(int(part) for part in numbers.group(0).split('.')) if numbers else ()


def solves_n():
    """The installed inputstream.sabr solves a stream address's n itself, given the player script's address
    (player_url): what playing from the TV player needs, whose SABR addresses carry n."""
    return version_tuple(xbmcaddon.Addon(ADDON_ID).getAddonInfo('version')) >= SOLVES_N_SINCE


def streaming(resp):
    """(SABR address, videoPlaybackUstreamerConfig) of a player response; either may be None."""
    config = (resp.get('playerConfig', {}).get('mediaCommonConfig', {})
              .get('mediaUstreamerRequestConfig', {}).get('videoPlaybackUstreamerConfig'))
    return resp.get('streamingData', {}).get('serverAbrStreamingUrl'), config


def format_id(fmt):
    """itag:lastModified[:xtags], as inputstream.sabr names a format."""
    text = '%d:%s' % (fmt['itag'], fmt.get('lastModified', '0'))
    return text + (':' + fmt['xtags'] if fmt.get('xtags') else '')


def video_entry(fmt):
    """itag:lastModified[:xtags]|bitrate|width|height, as inputstream.sabr reads a video format."""
    return '%s|%d|%d|%d' % (format_id(fmt), fmt.get('bitrate', 0), fmt.get('width', 0), fmt.get('height', 0))


def audio_entry(fmt):
    """itag:lastModified[:xtags]|trackId|language|flags|name|bitrate, as inputstream.sabr reads an audio format."""
    track = fmt.get('audioTrack') or {}
    lang, name, _ = mpd._audio_language(fmt)
    lowered = name.lower()
    flags = ''.join(flag for flag, on in (('d', track.get('audioIsDefault')), ('o', 'original' in lowered),
                                           ('u', 'dubbed' in lowered)) if on)
    return '|'.join((format_id(fmt), track.get('id', ''), lang if track else '', flags,
                     urllib.parse.quote(name, safe=''), str(fmt.get('bitrate', 0))))


def videos(formats, max_height=0, codec='any', allow_hdr=True, families=mpd.SUPPORTED_VIDEO):
    """The video formats to offer, lowest bitrate first: mpd's choice, in the Video codec setting's codec when
    it has any. SABR needs no direct address, so formats without one count too (the TV player's)."""
    offered = [f for f in mpd.select_video(formats, max_height, allow_hdr, direct=False, families=families)
               if f['itag'] not in NOT_OVER_SABR]
    if codec != 'any':
        offered = [f for f in offered if mpd.codec_family(mpd._mime_codec(f)[1]) == codec] or offered
    return sorted(offered, key=lambda f: f.get('bitrate', 0))


def has_hdr(formats):
    """Whether a video has HDR formats."""
    return any(mpd.is_hdr(f) for f in formats)


def hdr_videos(formats, max_height=0, codec='any', allow_hdr=True, families=mpd.SUPPORTED_VIDEO):
    """The video formats to offer of a video in HDR from the app clients, which are sent no others over SABR: its HDR
    ones, as videos() picks them; none with HDR off, or when it has no HDR in an allowed codec or the Video codec
    setting's codec."""
    return [f for f in videos(formats, max_height, codec, allow_hdr, families)
            if mpd.is_hdr(f) and mpd.codec_family(mpd._mime_codec(f)[1]) in families
            and codec in ('any', mpd.codec_family(mpd._mime_codec(f)[1]))]


def audios(formats, families=mpd.SUPPORTED_AUDIO, surround=True):
    """The audio formats to offer: mpd's choice, less those SABR refuses, with or without a direct address."""
    return [f for f in mpd.select_audio(formats, families, surround, direct=False)
            if f['itag'] not in NOT_OVER_SABR]


def best_video(offered):
    """The video format a live stream plays at: the tallest offered, the cheapest of those."""
    return max(offered, key=lambda f: (f.get('height', 0), -f.get('bitrate', 0)))


def start_video(offered):
    """The video format playback starts on: the tallest up to START_HEIGHT, else the shortest."""
    fitting = [f for f in offered if f.get('height', 0) <= START_HEIGHT]
    return max(fitting, key=lambda f: (f.get('height', 0), -f.get('bitrate', 0))) if fitting else offered[0]


def start_audio(offered, audio_pref='original', ui_lang='en', audio_codec='any'):
    """The audio format playback starts on: the track mpd would play by default (Kodi's language when asked
    and offered, else the original), in the preferred codec when offered, at its highest bitrate."""
    tracks = {mpd._audio_language(f) for f in offered}
    if audio_pref == 'kodi' and any(lang.split('-')[0] == ui_lang for lang, _, _ in tracks):
        track = [f for f in offered if mpd._audio_language(f)[0].split('-')[0] == ui_lang]
    else:
        track = [f for f in offered if mpd._audio_language(f)[2]] or offered
    preferred = [f for f in track if mpd._audio_family(f) == audio_codec] or track
    return max(preferred, key=lambda f: f.get('bitrate', 0))


def reload_address(port, video_id, client_key):
    """The service's address inputstream.sabr asks for a fresh SABR address."""
    return 'http://127.0.0.1:%s%s%s/%s' % (port, PATH, video_id, client_key)


def list_item(resp, client, offered_videos, offered_audios, video, audio, reload_url, player_url=None):
    """The ListItem inputstream.sabr plays the response's SABR address from, or None without one. `player_url`
    is the player script whose n inputstream.sabr solves, for an address that carries n."""
    url, config = streaming(resp)
    if not (url and config):
        return None
    li = xbmcgui.ListItem(path=url, offscreen=True)
    li.setContentLookup(False)
    li.setProperty('inputstream', ADDON_ID)
    properties = {
        'ustreamer_config': config,
        'video_format': format_id(video),
        'video_formats': ','.join(video_entry(f) for f in offered_videos),
        'audio_format': format_id(audio),
        'audio_tracks': ','.join(audio_entry(f) for f in offered_audios),
        'client_name': str(client['id']),
        'client_version': client['context']['clientVersion'],
        'user_agent': client['ua'],
        'reload_url': reload_url,
        'player_url': player_url,
    }
    for name, value in properties.items():
        if value:
            li.setProperty('%s.%s' % (ADDON_ID, name), value)
    return li


def reload_reply(resp):
    """The form-encoded reply to a reload from a fresh player response, or None when it has no SABR address."""
    url, config = streaming(resp)
    if not (url and config):
        return None
    return urllib.parse.urlencode({'url': url, 'ustreamer_config': config})
