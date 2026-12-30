# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Builds a static DASH manifest (SegmentBase / byte ranges) from InnerTube adaptiveFormats."""
import re
import struct
from functools import partial
from xml.sax.saxutils import escape, quoteattr

from .parser import text

# Codec families (see codec_family) a manifest offers.
SUPPORTED_VIDEO = ('avc1', 'vp9', 'av01')
FALLBACK_VIDEO = 'avc1'  # every device decodes H.264, so it plays when no allowed format is offered
SUPPORTED_AUDIO = ('mp4a', 'opus', 'ec-3', 'ac-3')
FALLBACK_AUDIO = 'mp4a'  # every device decodes AAC, so it plays when no allowed format is offered
DEFAULT_AUDIO = 'opus'  # the audio set ISA starts on when no format is preferred
# Subtitle formats: YouTube's timedtext fmt value -> (MIME type for the manifest, file extension).
SUBTITLE_FORMATS = {'vtt': ('text/vtt', 'vtt'), 'ttml': ('application/ttml+xml', 'ttml')}
TRANSFER_SCHEME = 'urn:mpeg:mpegB:cicp:TransferCharacteristics'
CHANNEL_SCHEME = 'urn:mpeg:dash:23003:3:audio_channel_configuration:2011'
HDR_TRANSFER = ('COLOR_TRANSFER_CHARACTERISTICS_SMPTEST2084', 'COLOR_TRANSFER_CHARACTERISTICS_ARIB_STD_B67')
SIDX_REFS = 16  # index entries rate_kind() checks
SIDX_READ = 400  # bytes of an index to fetch: its header and more than SIDX_REFS entries


def _mime_codec(fmt):
    match = re.match(r'([^;]+);\s*codecs="([^"]+)"', fmt.get('mimeType', ''))
    if not match:
        return None, None
    return match.group(1), match.group(2)


def codec_family(codec):
    codec = codec.lower()
    if codec.startswith(('vp9', 'vp09')):
        return 'vp9'
    return codec.split('.')[0]


def is_hdr(fmt):
    return fmt.get('colorInfo', {}).get('transferCharacteristics') in HDR_TRANSFER


def _playable(fmt, media, families):
    """A stream of this media type ('video'/'audio') in a supported codec, without DRM."""
    mime, codecs = _mime_codec(fmt)
    return bool(mime and mime.startswith(media + '/') and not fmt.get('drmFamilies')
                and codec_family(codecs) in families)


def _addressable(fmt):
    """A stream a manifest can address by byte ranges: a direct URL, and init and index ranges. SABR
    streams need none of them (see sabr.py), and the TV player's formats have no URL."""
    return bool(fmt.get('url')) and 'initRange' in fmt and 'indexRange' in fmt


def _usable(fmt, media, families, direct=True):
    """A playable stream (see _playable), and with `direct`, one a manifest can address."""
    return _playable(fmt, media, families) and (not direct or _addressable(fmt))


def _video_family(fmt):
    return codec_family(_mime_codec(fmt)[1])


def quality_of(fmt):
    """(height, fps, hdr, codec family) of a video format. Height is the short side, so a vertical
    1080x1920 is 1080. The codec is part of it because not every device decodes every codec: a low-end
    one may only manage H.264, or play VP9 or AV1 only at lower resolutions."""
    height = min(fmt.get('height', 0), fmt.get('width', 0)) or fmt.get('height', 0)
    return height, fmt.get('fps', 0), is_hdr(fmt), _video_family(fmt)


def qualities(formats, codec='any', allow_hdr=True, video_codecs=SUPPORTED_VIDEO):
    """The qualities a manifest can offer, as quality_of() tuples: tallest first, then highest frame rate,
    HDR before SDR, and at each of those the `codec` preference first, then AV1, VP9 and H.264."""
    order = [codec] + [c for c in reversed(SUPPORTED_VIDEO) if c != codec]
    found = {quality_of(f) for f in select_video(formats, allow_hdr=allow_hdr, families=video_codecs)}
    return sorted(found, key=lambda q: (-q[0], -q[1], not q[2], order.index(q[3]) if q[3] in order else len(order)))


def bitrate_of(formats, quality, video_codecs=SUPPORTED_VIDEO):
    """Bits per second of a quality's video, for telling a slow connection what it needs: the average
    rate where YouTube gives one (the peak rate otherwise), the highest when several formats share it."""
    rates = [f.get('averageBitrate') or f.get('bitrate') or 0
             for f in select_video(formats, quality=quality, families=video_codecs)]
    return int(max(rates, default=0))


def select_video(formats, max_height=0, allow_hdr=True, quality=None, direct=True, families=SUPPORTED_VIDEO):
    """The video formats to offer in the allowed codec `families`. When a video offers none of those, its
    H.264 (or failing that, any usable video) stands in, so it still plays. `quality` (a quality_of() tuple)
    keeps only that one quality. Every allowed codec stays in: the preferred one only goes first (see
    _group_videos). Without `direct`, formats without a direct address count too (SABR's)."""
    videos = [f for f in formats if _usable(f, 'video', SUPPORTED_VIDEO, direct) and (allow_hdr or not is_hdr(f))]
    allowed = [f for f in videos if _video_family(f) in families]
    videos = allowed or [f for f in videos if _video_family(f) == FALLBACK_VIDEO] or videos
    if quality:
        videos = [f for f in videos if quality_of(f) == tuple(quality)]
    if max_height:
        capped = [f for f in videos if min(f.get('height', 0), f.get('width', 0)) <= max_height]
        videos = capped or sorted(videos, key=lambda f: f.get('height', 0))[:1]
    return videos


def _is_drc(fmt):
    """YouTube's stable volume copy of an audio stream, which shares the original's itag."""
    return bool(fmt.get('isDrc')) or 'drc%3D1' in fmt.get('url', '')


def _audio_key(fmt):
    return fmt['itag'], (fmt.get('audioTrack') or {}).get('id')


def _plain_audio(formats, direct=True):
    """Usable audio (see _usable), leaving out stable volume copies of streams that are also offered as they
    are."""
    audios = [f for f in formats if _usable(f, 'audio', SUPPORTED_AUDIO, direct)]
    plain = {_audio_key(f) for f in audios if not _is_drc(f)}
    return [f for f in audios if not (_is_drc(f) and _audio_key(f) in plain)]


def _audio_family(fmt):
    return codec_family(_mime_codec(fmt)[1])


def _allowed_audio(fmt, families, surround):
    return _audio_family(fmt) in families and (surround or fmt.get('audioChannels', 2) <= 2)


def select_audio(formats, families=SUPPORTED_AUDIO, surround=True, direct=True):
    """Usable audio in the allowed codec `families`, stereo only unless `surround`. When a video offers
    none of those, its AAC (or failing that, any usable audio) stands in, so it still plays. Without
    `direct`, formats without a direct address count too (SABR's)."""
    audios = _plain_audio(formats, direct)
    allowed = [f for f in audios if _allowed_audio(f, families, surround)]
    return allowed or [f for f in audios if _audio_family(f) == FALLBACK_AUDIO] or audios


def rate_kind(index, fps):
    """Whether a video's frame rate is a whole number of frames a second ('whole') or 1000/1001 of one
    ('ntsc'), from the start of a format's segment index (its sidx box) and YouTube's whole fps for it.
    YouTube gives 23.976, 29.97 and 59.94 fps as 24, 30 and 60, and the index tells them apart: every
    segment lasts a whole number of frames. Returns (kind, reason), kind None when it can't tell."""
    if not fps:
        return None, 'no fps'
    if index[4:8] != b'sidx':
        return None, 'no index'
    body = 8  # the box's version byte
    version = index[body:body + 1]
    try:
        timescale = struct.unpack_from('>I', index, body + 8)[0]
        refs_at = body + (20 if version == b'\x00' else 28)
        count = struct.unpack_from('>H', index, refs_at + 2)[0]
    except struct.error:
        return None, 'short index'
    # only the start of a long index is read: check the entries that arrived
    held = (len(index) - refs_at - 4) // 12
    durations = [struct.unpack_from('>I', index, refs_at + 4 + 12 * i + 4)[0]
                 for i in range(min(count, held, SIDX_REFS))]
    if count and not durations:
        return None, 'short index'
    if not timescale or not durations:
        return None, 'empty index'
    whole = timescale % fps == 0 and all(d % (timescale // fps) == 0 for d in durations)
    step = timescale * 1001
    ntsc = step % (fps * 1000) == 0 and all(d % (step // (fps * 1000)) == 0 for d in durations)
    if whole != ntsc:
        return ('whole' if whole else 'ntsc'), ''
    return None, 'both rates fit' if whole else 'neither rate fits'


def index_candidates(formats):
    """MP4 video formats whose index rate_kind() can read, smallest first, each with the byte range to
    fetch: the start of its index, at most SIDX_READ bytes."""
    videos = [f for f in select_video(formats) if _mime_codec(f)[0] == 'video/mp4' and f.get('fps')]
    out = []
    for fmt in sorted(videos, key=lambda f: f.get('bitrate') or f.get('averageBitrate') or 0):
        start, end = int(fmt['indexRange']['start']), int(fmt['indexRange']['end'])
        out.append((fmt, '%d-%d' % (start, min(end, start + SIDX_READ - 1))))
    return out


def frame_rate(fps, kind=None):
    """The manifest's frameRate for YouTube's whole `fps`: 1000/1001 of it when the video is 'ntsc'."""
    return '%d/1001' % (fps * 1000) if kind == 'ntsc' else str(fps)


def _duration(formats, fallback):
    for fmt in formats:
        if fmt.get('approxDurationMs'):
            return int(fmt['approxDurationMs']) / 1000.0
    return float(fallback or 0)


def _representation(fmt, codecs, extra='', rate=None):
    attrs = ['id="%s"' % fmt['itag'], 'codecs=%s' % quoteattr(codecs),
             'bandwidth="%d"' % (fmt.get('bitrate') or fmt.get('averageBitrate') or 0)]
    if fmt.get('width'):
        attrs.append('width="%d" height="%d"' % (fmt['width'], fmt['height']))
    if fmt.get('fps'):
        attrs.append('frameRate="%s"' % frame_rate(fmt['fps'], rate))
    if fmt.get('audioSampleRate'):
        attrs.append('audioSamplingRate="%s"' % fmt['audioSampleRate'])
    out = ['      <Representation %s>' % ' '.join(attrs)]
    if extra:
        out.append(extra)
    out.append('        <BaseURL>%s</BaseURL>' % escape(fmt['url']))
    out.append('        <SegmentBase indexRange="%s-%s">' % (fmt['indexRange']['start'], fmt['indexRange']['end']))
    out.append('          <Initialization range="%s-%s"/>' % (fmt['initRange']['start'], fmt['initRange']['end']))
    out.append('        </SegmentBase>')
    out.append('      </Representation>')
    return out


def _audio_language(fmt):
    track = fmt.get('audioTrack') or {}
    track_id = track.get('id', '')
    lang = track_id.split('.')[0] if track_id else 'und'
    return lang or 'und', track.get('displayName', ''), bool(track.get('audioIsDefault', not track))


def _group_videos(videos, codec='any'):
    """One group per container + codec family (+ HDR) so ISA can switch within it. The `codec` preference
    comes first, as the set ISA starts on; the rest stay for the viewer to switch to. Then tallest first, and
    HDR before SDR at the same height: HDR formats are only here when allowed, and a video's VP9 HDR and
    SDR streams are often both 2160p, where YouTube lists SDR first."""
    groups = {}
    for fmt in videos:
        mime, codecs = _mime_codec(fmt)
        groups.setdefault((mime, codec_family(codecs), is_hdr(fmt)), []).append(fmt)
    return sorted(groups.items(), key=lambda kv: (kv[0][1] != codec, -max(f.get('height', 0) for f in kv[1]),
                                                  not kv[0][2]))


def _similar_video(fmt):
    """What makes two video streams the same to watch: height, frame rate and HDR, whatever the codec."""
    return quality_of(fmt)[:3]


def _drop_similar_videos(groups):
    """The video groups with each quality kept only in the first group that has it, so a later codec
    offers only the qualities the ones before it lack; a group left with none goes."""
    seen = set()
    kept = []
    for key, group in groups:
        fresh = [fmt for fmt in group if _similar_video(fmt) not in seen]
        seen.update(_similar_video(fmt) for fmt in group)
        if fresh:
            kept.append((key, fresh))
    return kept


def _video_set(set_id, mime, hdr, group, main, rate=None):
    out = ['    <AdaptationSet id="%d" contentType="video" mimeType="%s"%s subsegmentAlignment="true" '
           'startWithSAP="1" scanType="progressive">' % (set_id, mime, ' default="true"' if main else ''),
           '      <Role schemeIdUri="urn:mpeg:dash:role:2011" value="%s"/>' % ('main' if main else 'alternate')]
    if hdr:
        # CICP transfer characteristics: 16 = PQ (HDR10), 18 = HLG
        pq = 'SMPTEST2084' in group[0]['colorInfo']['transferCharacteristics']
        out.append('      <SupplementalProperty schemeIdUri="%s" value="%s"/>'
                   % (TRANSFER_SCHEME, '16' if pq else '18'))
    for fmt in sorted(group, key=lambda f: (f.get('height', 0), f.get('bitrate', 0))):
        out.extend(_representation(fmt, _mime_codec(fmt)[1], rate=rate))
    out.append('    </AdaptationSet>')
    return out


def _group_audios(audios):
    """One group per language/track + codec: {(lang, name, original, mime, family): [formats]}."""
    groups = {}
    for fmt in audios:
        mime, codecs = _mime_codec(fmt)
        lang, name, default = _audio_language(fmt)
        groups.setdefault((lang, name, default, mime, codec_family(codecs)), []).append(fmt)
    return groups


def _similar_audio(key, fmt):
    """What makes two audio streams the same to listen to: the track (language, name, original) and the
    number of channels, whatever the codec."""
    return key[:3], fmt.get('audioChannels', 2)


def _drop_similar_audios(groups):
    """The audio groups (in manifest order) with each track and channel count kept only in the first group
    that has it; a group left with none goes."""
    seen = set()
    kept = []
    for key, group in groups:
        fresh = [fmt for fmt in group if _similar_audio(key, fmt) not in seen]
        seen.update(_similar_audio(key, fmt) for fmt in group)
        if fresh:
            kept.append((key, fresh))
    return kept


def _main_audio_test(groups, audio_pref, ui_lang):
    """A predicate for the audio group to play by default: Kodi's language when asked and offered, else original."""
    langs = {key[0] for key in groups}
    if audio_pref == 'kodi' and any(lang.split('-')[0] == ui_lang for lang in langs):
        return lambda key: key[0].split('-')[0] == ui_lang
    return lambda key: key[2]


def _audio_set(set_id, key, group, main):
    lang, name, default, mime, family = key
    title = '%s (%s)' % (name, family.upper()) if name else family.upper()
    out = ['    <AdaptationSet id="%d" contentType="audio" mimeType="%s" lang="%s" name=%s%s%s '
           'subsegmentAlignment="true" startWithSAP="1">'
           % (set_id, mime, escape(lang), quoteattr(title),
              ' default="true"' if main else '', ' original="true"' if default else ''),
           '      <Label>%s</Label>' % escape(title),
           '      <Role schemeIdUri="urn:mpeg:dash:role:2011" value="%s"/>' % ('main' if main else 'alternate')]
    for fmt in sorted(group, key=lambda f: f.get('bitrate', 0)):
        channels = fmt.get('audioChannels', 2)
        extra = '        <AudioChannelConfiguration schemeIdUri="%s" value="%d"/>' % (CHANNEL_SCHEME, channels)
        out.extend(_representation(fmt, _mime_codec(fmt)[1], extra))
    out.append('    </AdaptationSet>')
    return out


def _subtitle_set(set_id, index, sub):
    """A subtitle side file (WebVTT or TTML) as an AdaptationSet of its own."""
    asr = sub.get('kind') == 'asr'
    mime = SUBTITLE_FORMATS[sub.get('format', 'vtt')][0]
    return ['    <AdaptationSet id="%d" contentType="text" mimeType="%s" lang="%s" name=%s%s%s>'
            # The language without its region (en-US -> en): Kodi turns "en" into "eng" but keeps "en-US" as
            # it is, so add-ons that choose subtitles by language would only match YouTube's "en" tracks.
            % (set_id, mime, escape(sub['lang'].split('-')[0]), quoteattr(sub['label']),
               ' forced="true"' if sub.get('forced') else '', ' impaired="true"' if asr else ''),
            '      <Label>%s</Label>' % escape(sub['label']),
            '      <Role schemeIdUri="urn:mpeg:dash:role:2011" value="%s"/>' % ('caption' if asr else 'subtitle'),
            '      <Representation id="sub%d" bandwidth="0">' % index,
            '        <BaseURL>%s</BaseURL>' % escape(sub['url']),
            '      </Representation>',
            '    </AdaptationSet>']


def _best_only(groups, best):
    """Of (key, formats) groups, only the first (the one playback starts on), holding only its `best` format."""
    return [(groups[0][0], [max(groups[0][1], key=best)])] if groups else []


def _best_video(fmt):
    return fmt.get('height', 0), fmt.get('fps', 0), fmt.get('bitrate', 0)


def _best_audio(fmt):
    return fmt.get('bitrate', 0)


def _adaptation_sets(videos, codec, audios, audio_pref, ui_lang, subtitles, rate=None, audio_codec='any',
                     remove_similar=False, single_video=False, single_audio=False):
    """A maker per AdaptationSet in manifest order (video with the preferred codec first, audio with the
    default track first and the preferred format before others, subtitles); each takes the set's id and
    returns its lines. `remove_similar` leaves out streams an earlier set already offers in another codec.
    `single_video` and `single_audio` keep only the stream playback would start on: the first set's best."""
    video_groups = _group_videos(videos, codec)
    if remove_similar:
        video_groups = _drop_similar_videos(video_groups)
    if single_video:
        video_groups = _best_only(video_groups, _best_video)
    for index, ((mime, _family, hdr), group) in enumerate(video_groups):
        yield partial(_video_set, mime=mime, hdr=hdr, group=group, main=index == 0, rate=rate)
    groups = _group_audios(audios)
    is_main = _main_audio_test(groups, audio_pref, ui_lang)
    first = audio_codec if audio_codec in SUPPORTED_AUDIO else DEFAULT_AUDIO
    audio_groups = sorted(groups.items(), key=lambda kv: (not is_main(kv[0]), kv[0][4] != first))
    if remove_similar:
        audio_groups = _drop_similar_audios(audio_groups)
    if single_audio:
        audio_groups = _best_only(audio_groups, _best_audio)
    for key, group in audio_groups:
        yield partial(_audio_set, key=key, group=group, main=is_main(key))
    for index, sub in enumerate(subtitles or []):
        yield partial(_subtitle_set, index=index, sub=sub)


def _mpd_open(duration):
    return ['<?xml version="1.0" encoding="UTF-8"?>',
            '<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011" '
            'type="static" minBufferTime="PT1.5S" mediaPresentationDuration="PT%.3fS">' % duration,
            '  <Period>']


def build(player_resp, max_height=0, codec='any', allow_hdr=True, audio_pref='original', ui_lang='en',
          subtitles=None, quality=None, rate=None, audio_codecs=SUPPORTED_AUDIO, audio_codec='any',
          surround=True, remove_similar=False, single_video=False, single_audio=False,
          video_codecs=SUPPORTED_VIDEO):
    """Returns the MPD as a string, or None when there is nothing usable. Video is limited to `video_codecs`
    (up to `max_height`, when given), so ISA's Manual OSD and Ask quality modes can offer every allowed
    quality and codec; `codec` only decides which video set ISA starts on. With `remove_similar`, a quality
    or audio track is offered once, in the first codec that has it. Audio is limited to `audio_codecs` (and
    stereo unless `surround`), with `audio_codec` first. `rate` is rate_kind()'s answer for the video: with
    'ntsc' the frame rates are 1000/1001 of YouTube's, otherwise YouTube's own. `single_video` and
    `single_audio` offer only the stream playback would start on (see _adaptation_sets), for players that
    read every stream offered before they start (MPV)."""
    formats = player_resp.get('streamingData', {}).get('adaptiveFormats', [])
    videos = select_video(formats, max_height, allow_hdr, quality, families=video_codecs)
    audios = select_audio(formats, audio_codecs, surround)
    if not videos or not audios:
        return None
    out = _mpd_open(_duration(videos + audios, player_resp.get('videoDetails', {}).get('lengthSeconds')))
    for set_id, make in enumerate(_adaptation_sets(videos, codec, audios, audio_pref, ui_lang, subtitles, rate,
                                                   audio_codec, remove_similar, single_video, single_audio)):
        out.extend(make(set_id))
    out.extend(['  </Period>', '</MPD>'])
    return '\n'.join(out)


def build_audio(player_resp, audio_pref='original', ui_lang='en', audio_codecs=SUPPORTED_AUDIO, audio_codec='any',
                surround=True, remove_similar=False, single_audio=False):
    """An audio-only manifest: the audio sets build() would offer (the same formats, surround, preferred
    format, similar streams removed and `single_audio`), without video or subtitles. None when there is no
    usable audio."""
    formats = player_resp.get('streamingData', {}).get('adaptiveFormats', [])
    audios = select_audio(formats, audio_codecs, surround)
    if not audios:
        return None
    out = _mpd_open(_duration(audios, player_resp.get('videoDetails', {}).get('lengthSeconds')))
    for set_id, make in enumerate(_adaptation_sets([], 'any', audios, audio_pref, ui_lang, None,
                                                   audio_codec=audio_codec, remove_similar=remove_similar,
                                                   single_audio=single_audio)):
        out.extend(make(set_id))
    out.extend(['  </Period>', '</MPD>'])
    return '\n'.join(out)


def _translation_source(tracks):
    """The track to machine-translate from: a translatable native track, else any translatable one."""
    return next((t for t in tracks if t.get('kind') != 'asr' and t.get('isTranslatable', True)), None) or \
        next((t for t in tracks if t.get('isTranslatable', True)), None)


def _translatable_code(lang, translatable):
    """YouTube's code for a wanted language ('pt' may only be offered as 'pt-PT'), or None."""
    if not translatable or lang in translatable:
        return lang
    return next((code for code in translatable if code.split('-')[0] == lang.split('-')[0]), None)


def _native_subtitles(tracks, include_asr, fmt='vtt'):
    for track in tracks:
        kind = track.get('kind', '')
        if kind == 'asr' and not include_asr:
            continue
        lang = track.get('languageCode', 'und')
        yield {'lang': lang, 'label': text(track.get('name')) or lang, 'kind': kind, 'format': fmt,
               'url': track['baseUrl'] + '&fmt=' + fmt}


def _translated_subtitles(renderer, source, native, translate_to, fmt='vtt'):
    """Machine translations of `source` into the wanted languages that have no uploaded track. None into
    `source`'s own language: a video with only auto-generated English would get an English "translation" of that
    same track, which brings no subtitles, and Turn on subtitles automatically could pick it."""
    languages = renderer.get('translationLanguages', [])
    translatable = {t.get('languageCode') for t in languages}
    names = {t.get('languageCode'): text(t.get('languageName')) for t in languages}
    source_lang = source.get('languageCode', '').split('-')[0]
    for wanted in translate_to or []:
        if not wanted or wanted.split('-')[0] in native or wanted.split('-')[0] == source_lang:
            continue
        lang = _translatable_code(wanted, translatable)
        if lang:
            yield {'lang': lang, 'label': '%s (%s)' % (names.get(lang) or lang, 'auto-translated'),
                   'kind': 'translated', 'format': fmt,
                   'url': source['baseUrl'] + '&fmt=%s&tlang=%s' % (fmt, lang)}


def _in_languages(sub, languages):
    return sub['lang'].split('-')[0] in {lang.split('-')[0] for lang in languages if lang}


def _preferred_subtitles(subs, languages, english_fallback):
    """The tracks in `languages`; with `english_fallback`, the English ones when there are none."""
    kept = [sub for sub in subs if _in_languages(sub, languages)]
    if not kept and english_fallback:
        kept = [sub for sub in subs if _in_languages(sub, ['en'])]
    return kept


def subtitle_tracks(player_resp, include_asr=True, translate_to=None, mode='all', fmt='vtt'):
    """Caption tracks to offer: native tracks, auto-generated (optional) and machine translations
    into the requested languages when no native track exists. `mode` narrows them: 'off' offers none,
    'preferred' only those in `translate_to`'s languages, 'preferred_en' those or else English. `fmt` is
    the format YouTube sends them in, 'vtt' or 'ttml'."""
    renderer = player_resp.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
    tracks = renderer.get('captionTracks', [])
    if mode == 'off' or not tracks:
        return []
    fmt = fmt if fmt in SUBTITLE_FORMATS else 'vtt'
    # Uploaded tracks before auto-generated ones, which YouTube may list first: the first of a language is the one
    # chosen for it (see playback.subtitle_index).
    subs = sorted(_native_subtitles(tracks, include_asr, fmt), key=lambda sub: sub['kind'] == 'asr')
    native = {sub['lang'].split('-')[0] for sub in subs if sub['kind'] != 'asr'}
    source = _translation_source(tracks)
    if source is not None:
        subs.extend(_translated_subtitles(renderer, source, native, translate_to, fmt))
    if mode in ('preferred', 'preferred_en'):
        return _preferred_subtitles(subs, translate_to or [], mode == 'preferred_en')
    return subs
