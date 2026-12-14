# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""A live stream's chat, as YouTube's web client reads it: the TV and mobile clients the add-on otherwise uses don't
carry it. The web client's watch page (next) has the chat panel with the first token, or the reason there's no
chat ("Chat is disabled for this live stream."); live_chat/get_live_chat answers a token with the messages since,
the token for the next read and how long to wait for it. Reading it needs no sign-in."""
from . import parser

DEFAULT_WAIT = 5.0  # seconds between reads when YouTube doesn't say
MIN_WAIT = 1.0
MESSAGE_KINDS = ('liveChatTextMessageRenderer', 'liveChatPaidMessageRenderer', 'liveChatMembershipItemRenderer')


def first_token(resp):
    """The token for a live stream's chat from the web client's watch page, or None when it has none."""
    for node in parser.walk_dicts(resp):
        chat = node.get('liveChatRenderer')
        if isinstance(chat, dict):
            for continuation in chat.get('continuations', []):
                for data in continuation.values():
                    if isinstance(data, dict) and data.get('continuation'):
                        return data['continuation']
    return None


def unavailable_message(resp):
    """YouTube's reason a live stream has no chat ("Chat is disabled for this live stream."), or ''."""
    for node in parser.walk_dicts(resp):
        bar = node.get('conversationBarRenderer')
        if isinstance(bar, dict):
            return parser.text(bar.get('availabilityMessage', {}).get('messageRenderer', {}).get('text'))
    return ''


def parse(reply):
    """(messages, token for the next read or None, seconds to wait before it) from a get_live_chat reply. A
    message is {'id', 'author', 'thumb', 'text', 'amount'}: 'thumb' is the author's picture, 'amount' a Super Chat's,
    '' for others."""
    chat = reply.get('continuationContents', {}).get('liveChatContinuation', {})
    messages = [message for message in (_message(action) for action in chat.get('actions', [])) if message]
    token, wait = _next_read(chat.get('continuations', []))
    return messages, token, wait


def _next_read(continuations):
    for continuation in continuations:
        for data in continuation.values():
            if isinstance(data, dict) and data.get('continuation'):
                return data['continuation'], max(MIN_WAIT, int(data.get('timeoutMs') or 0) / 1000.0 or DEFAULT_WAIT)
    return None, 0


def _message(action):
    item = action.get('addChatItemAction', {}).get('item', {})
    for kind in MESSAGE_KINDS:
        renderer = item.get(kind)
        if renderer:
            return {'id': renderer.get('id', ''), 'author': parser.text(renderer.get('authorName')),
                    'thumb': parser.best_thumb(renderer.get('authorPhoto', {}).get('thumbnails')),
                    'text': message_text(renderer.get('message') or renderer.get('headerSubtext')),
                    'amount': parser.text(renderer.get('purchaseAmountText'))}
    return None


def message_text(node):
    """A message's text, its emoji included: a standard emoji as itself, a channel's own as its shortcut."""
    if not isinstance(node, dict):
        return ''
    if 'simpleText' in node:
        return node['simpleText']
    return ''.join(_run_text(run) for run in node.get('runs', []))


def _run_text(run):
    if 'text' in run:
        return run['text']
    emoji = run.get('emoji') or {}
    if emoji.get('isCustomEmoji'):
        return (emoji.get('shortcuts') or [''])[0]
    return emoji.get('emojiId') or (emoji.get('shortcuts') or [''])[0]
