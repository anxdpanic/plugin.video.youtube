# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""A video's comments, as the TV client's watch page gives them.

The watch page (next) has a Comments panel with a token for each order (Top, Newest). Sending a token back
to next returns a page of about 20 comment threads and a token for the next page. A comment with replies
has a token of its own, whose page starts with the comment itself and then lists its replies."""
from . import parser

SECTION = 'comment-item-section'
TOP, NEWEST = 'top', 'newest'


def _comment_panel(resp):
    """The watch page's Comments panel, or None when the video's comments are off."""
    for panel in resp.get('engagementPanels', []):
        renderer = panel.get('engagementPanelSectionListRenderer', {})
        for section in renderer.get('content', {}).get('sectionListRenderer', {}).get('contents', []):
            if section.get('itemSectionRenderer', {}).get('sectionIdentifier') == SECTION:
                return renderer
    return None


def _reload_token(node):
    for continuation in node.get('continuations', []):
        token = continuation.get('reloadContinuationData', {}).get('continuation')
        if token:
            return token
    return None


def order_tokens(resp):
    """{'top': token, 'newest': token} for the video's comments, or {} when they're off. The panel's
    own section holds the Top token when the order menu is missing."""
    panel = _comment_panel(resp)
    if not panel:
        return {}
    header = panel.get('header', {}).get('engagementPanelTitleHeaderRenderer', {})
    items = header.get('menu', {}).get('sortFilterSubMenuRenderer', {}).get('subMenuItems', [])
    tokens = {}
    for order, item in zip((TOP, NEWEST), items):
        token = item.get('continuation', {}).get('reloadContinuationData', {}).get('continuation')
        if token:
            tokens[order] = token
    if TOP not in tokens:
        section = panel['content']['sectionListRenderer']['contents'][0]['itemSectionRenderer']
        token = _reload_token(section)
        if token:
            tokens[TOP] = token
    return tokens


def parse_comment(renderer):
    """A commentRenderer as {'id', 'author', 'thumb', 'text', 'likes', 'published', 'replies', 'replies_token'}."""
    return {
        'id': renderer.get('commentId', ''),
        'author': parser.text(renderer.get('authorText')),
        'thumb': parser.best_thumb(renderer.get('authorThumbnail', {}).get('thumbnails', [])),
        'text': parser.text(renderer.get('contentText')).replace('\r', ''),
        'likes': parser.text(renderer.get('voteCount')),
        'published': parser.text(renderer.get('publishedTimeText')),
        'replies': int(renderer.get('replyCount') or 0),
        'replies_token': _reload_token(_replies_section(renderer)) if renderer.get('replyCount') else None,
    }


def _replies_section(renderer):
    """The section in a comment's Replies panel that holds the token for its replies."""
    panel = renderer.get('detailViewEndpoint', {}).get('showEngagementPanelEndpoint', {}).get('engagementPanel', {})
    contents = panel.get('engagementPanelSectionListRenderer', {}).get('content', {}).get(
        'sectionListRenderer', {}).get('contents', [])
    return contents[0].get('itemSectionRenderer', {}) if contents else {}


def _renderer(content):
    """The commentRenderer of a page's entry: a thread's comment, or a comment on its own (a replies page
    starts with the comment replied to)."""
    if 'commentRenderer' in content:
        return content['commentRenderer']
    return content.get('commentThreadRenderer', {}).get('comment', {}).get('commentRenderer')


def parse_page(resp):
    """A page of comments: ([comment, ...], next page token or None)."""
    body = resp.get('continuationContents', {}).get('itemSectionContinuation', {})
    found = [parse_comment(r) for r in map(_renderer, body.get('contents', [])) if r]
    token = None
    for continuation in body.get('continuations', []):
        token = continuation.get('nextContinuationData', {}).get('continuation') or token
    return found, token
