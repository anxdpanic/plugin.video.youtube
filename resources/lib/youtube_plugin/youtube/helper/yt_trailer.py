# -*- coding: utf-8 -*-
"""

    Copyright (C) 2026 plugin.video.youtube

    SPDX-License-Identifier: GPL-2.0-only
    See LICENSES/GPL-2.0-only for more information.

    YouTube asks for a signed-in adult before it plays some trailers. The same
    trailer can also be on another channel, where YouTube shows it to everyone.
    This finds that one. It signs nobody in and unlocks nothing: a video that
    is not a trailer, or has no open copy, is refused as before.
"""

from __future__ import absolute_import, division, unicode_literals

import re
import unicodedata

API_URL = 'https://www.youtube.com/youtubei/v1/'
WEB_CLIENT = {
    'clientName': 'WEB',
    'clientVersion': '2.20261215.01.00',
    'hl': 'en',
    'gl': 'US',
}
MAX_TRIES = 3
SECONDS_APART = 15  # channels add their own opening or closing card

AGE_CHECK = re.compile(r'confirm your age|inappropriate', re.I)
TRAILER = re.compile(r'\b(?:trailer|teaser)\b', re.I)
BRACKETS = re.compile(r'\([^)]*\)|\[[^\]]*\]')
SEPARATOR = re.compile(r'\s+[-:]\s+|:\s+$|^\s*:|[|\u2013\u2014\u2022]')
# What follows a film's name in the title of its trailer
LABEL = re.compile(
    r'\b(?:(?:new|final|first|main|exclusive|theatrical|international'
    r'|red.?band|green.?band|restricted|uncensored|uncut|hd|4k|uhd)\s+)*'
    r'(?:official|trailer|teaser)\b.*', re.I)
LABEL_FIRST = re.compile(
    r'^\s*(?:(?:the|new|final|first|main|exclusive|red.?band|green.?band'
    r'|official|teaser|trailer|hd|4k|#?\d)\s*)+(?=[-:|\u2013\u2014])', re.I)
YEAR = re.compile(r'\b(?:19|20)\d\d\b')
OTHER_KIND = re.compile(
    r'\b(?:reaction|reacts?|review|explained|breakdown|parody|honest|concept'
    r'|fan.?made|fake|recut|remake|reversed|scenes?|clips?|interview'
    r'|italiano|espa\u00f1ol|castellano|latino|deutsch|german|french|vf|vost(?:fr)?'
    r'|legendado|dublado|hindi|tamil|telugu|dubbed)\b', re.I)


def film_name(title):
    """The film's name in the title of a trailer, in plain small letters.
    Empty when the title does not say it is a trailer."""
    if not TRAILER.search(title or ''):
        return ''
    title = BRACKETS.sub(' ', title)
    title = LABEL_FIRST.sub('', title)
    for part in SEPARATOR.split(title):
        name = _plain(LABEL.sub('', part))
        # "The Lodge 2019 Trailer", but not the film "1917"
        name = re.sub(r'(?<=\S)\s+(?:19|20)\d\d$', '', name)
        if name:
            return name
    return ''


def _plain(text):
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub('[\u2019\'`]', '', text).replace('&', ' and ')
    return ' '.join(re.sub(r'[^\w]+', ' ', text, flags=re.U).split())


def _get(data, *path):
    for key in path:
        try:
            data = data[key]
        except (KeyError, IndexError, TypeError):
            return None
    return data


def _text(data):
    if not isinstance(data, dict):
        return ''
    runs = data.get('runs')
    if runs:
        return ''.join(run.get('text') or '' for run in runs)
    return data.get('simpleText') or ''


def _seconds(text):
    seconds = 0
    for part in (text or '').split(':'):
        if not part.isdigit():
            return 0
        seconds = seconds * 60 + int(part)
    return seconds


def _found_videos(data):
    if isinstance(data, dict):
        video = data.get('videoRenderer')
        if isinstance(video, dict):
            yield video
        else:
            for value in data.values():
                for video in _found_videos(value):
                    yield video
    elif isinstance(data, list):
        for value in data:
            for video in _found_videos(value):
                yield video


def same_trailers(wanted, results):
    """(video id, channel) of the search results that are the wanted trailer,
    the best first: verified channels, then the nearest length, then views."""
    title = _get(wanted, 'videoDetails', 'title') or ''
    length = _seconds(_get(wanted, 'videoDetails', 'lengthSeconds'))
    name = film_name(title)
    if not name or not length:
        return []
    published = _get(wanted, 'microformat', 'playerMicroformatRenderer',
                     'publishDate')
    published = int(published[:4]) if published else None

    found = {}
    for video in _found_videos(results):
        video_id = video.get('videoId')
        title = _text(video.get('title'))
        apart = abs(_seconds(_text(video.get('lengthText'))) - length)
        if (not video_id
                or apart > SECONDS_APART
                or film_name(title) != name
                or OTHER_KIND.search(title)):
            continue
        years = [int(year) for year in YEAR.findall(title)]
        if published and years and not any(
                -1 <= year - published <= 2 for year in years):
            continue
        verified = any('VERIFIED' in (_get(badge, 'metadataBadgeRenderer',
                                           'style') or '')
                       for badge in video.get('ownerBadges') or [])
        views = re.sub(r'\D', '', _text(video.get('viewCountText'))) or 0
        found[video_id] = (
            (not verified, apart, -int(views)),
            _text(video.get('ownerText')),
        )
    return [(video_id, found[video_id][1])
            for video_id in sorted(found, key=lambda key: found[key][0])]


def load_stream_info(client, refusal, find_copy, video_id, **options):
    """client.load_stream_info, but with find_copy, for a trailer that YouTube
    refuses with an age check, that of an open copy: (video id, streams, item,
    channel). The channel is None when it is the video asked for. Raises the
    first refusal when there is no open copy."""
    try:
        streams, item = client.load_stream_info(video_id=video_id, **options)
        return video_id, streams, item, None
    except refusal as exc:
        refused = exc

    # Out of the except block, or every error logged from here on would repeat
    # the age check
    if find_copy and AGE_CHECK.search(refused.get_message() or ''):
        for other_id, channel in _elsewhere(client, video_id):
            try:
                streams, item = client.load_stream_info(video_id=other_id,
                                                        **options)
            except refusal:
                continue
            if streams:
                return other_id, streams, item, channel
    raise refused


def _elsewhere(client, video_id):
    """The first MAX_TRIES of same_trailers for a refused video."""

    def ask(endpoint, **body):
        body['context'] = {'client': WEB_CLIENT}
        return client.request(
            API_URL + endpoint,
            method='POST',
            params={'prettyPrint': 'false'},
            json=body,
            headers={'User-Agent': 'Mozilla/5.0'},
            response_hook=client._response_hook_json,
            error_title='Looking for the same trailer failed',
            raise_exc=False,
            cache=False,
        )

    wanted = ask('player', videoId=video_id)
    title = _get(wanted, 'videoDetails', 'title') or ''
    if not film_name(title):
        return []
    # The whole title brings the trailer with its number: "Official Trailer 2"
    found = same_trailers(wanted, ask('search', query=title))
    return [other for other in found if other[0] != video_id][:MAX_TRIES]
