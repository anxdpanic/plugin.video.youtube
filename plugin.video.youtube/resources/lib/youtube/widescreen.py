# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""16:9 pictures for videos YouTube lists with a 4:3 one.

For some videos YouTube's answers name only 4:3 pictures (sddefault 640x480, hqdefault 480x360): the 16:9
frame with black bars above and below, which looks out of place among the other videos' 16:9 pictures.
Most of those videos also have hq720 (1280x720, 16:9), but not all (57 of 60 tried on 2026-12-10; the
others were low-resolution uploads), and Kodi shows nothing for a picture that isn't there. Every video
has mqdefault (320x180, 16:9).

So a list points Kodi at the service's /widescreen/<video id> instead, as it does for channel avatars
(see art.avatar_address): when Kodi first draws the picture, the service asks whether hq720 exists and
sends Kodi on to it, or to mqdefault. Kodi then keeps the image under that address, so each video is
asked about once. hq720 without a query is the video's main picture, the creator's own included (their
_custom_ names only answer with YouTube's signed query)."""
import re

import xbmcgui

from . import http, kodi

PATH = '/widescreen/'  # the service's address for a video's 16:9 picture, + the video id
# Also a creator's own picture (sddefault_custom_1, its signed query only names it) and any query that
# doesn't resize (?v=...); a resizing one (sqp=...-oaymw...) has cropped the bars already.
LETTERBOXED = re.compile(r'^https://i\.ytimg\.com/vi(?:_webp)?/([\w-]{11})/(?:hq|sd)default(?:_custom_\d+)?'
                         r'\.(?:jpg|webp)(?:\?(?![^/]*-oaymw)[^/]*)?$')
LARGE = 'https://i.ytimg.com/vi/%s/hq720.jpg'
SMALL = 'https://i.ytimg.com/vi/%s/mqdefault.jpg'


def address(url):
    """Where Kodi gets a video picture: the service's 16:9 address for a 4:3 one while the service is
    running; any other picture unchanged."""
    match = LETTERBOXED.match(url or '')
    if not match:
        return url
    port = xbmcgui.Window(10000).getProperty(http.PORT_PROPERTY)
    return 'http://127.0.0.1:%s%s%s' % (port, PATH, match.group(1)) if port else url


def picture(video_id):
    """A video's 16:9 picture: hq720 when YouTube has it, else mqdefault."""
    try:
        http.request(LARGE % video_id, method='HEAD', timeout=10)
    except http.HTTPError as exc:
        if exc.status != 404:
            kodi.log('could not ask for %s\'s 16:9 picture: %s' % (video_id, exc))
        return SMALL % video_id
    return LARGE % video_id
