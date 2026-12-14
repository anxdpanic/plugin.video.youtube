from resources.lib.youtube import livechat


def watch_page_with_chat(token='FIRST'):
    """The web client's watch page for a live stream with chat, as it nests the chat panel."""
    return {'contents': {'twoColumnWatchNextResults': {'conversationBar': {'liveChatRenderer': {
        'continuations': [{'reloadContinuationData': {'continuation': token, 'clickTrackingParams': 'x'}}],
        'header': {}}}}}}


def text_message(author, runs, message_id='m1'):
    return {'addChatItemAction': {'item': {'liveChatTextMessageRenderer': {
        'id': message_id, 'authorName': {'simpleText': author}, 'message': {'runs': runs}}}}}


def reply(actions=(), continuation=None, timeout_ms=10000, kind='invalidationContinuationData'):
    chat = {'actions': list(actions)}
    if continuation:
        chat['continuations'] = [{kind: {'continuation': continuation, 'timeoutMs': timeout_ms}}]
    return {'continuationContents': {'liveChatContinuation': chat}}


def test_the_first_token_comes_from_the_watch_pages_chat_panel():
    assert livechat.first_token(watch_page_with_chat('TOKEN')) == 'TOKEN'
    assert livechat.first_token({'contents': {}}) is None


def test_a_stream_without_chat_says_why():
    page = {'contents': {'twoColumnWatchNextResults': {'conversationBar': {'conversationBarRenderer': {
        'availabilityMessage': {'messageRenderer': {'text': {'runs': [
            {'text': 'Chat is disabled for this live stream.'}]}}}}}}}}
    assert livechat.first_token(page) is None
    assert livechat.unavailable_message(page) == 'Chat is disabled for this live stream.'
    assert livechat.unavailable_message({}) == ''


def test_messages_their_emoji_the_next_token_and_the_wait():
    welcome = {'addChatItemAction': {'item': {'liveChatViewerEngagementMessageRenderer': {
        'message': {'runs': [{'text': 'Welcome to live chat!'}]}}}}}
    paid = {'addChatItemAction': {'item': {'liveChatPaidMessageRenderer': {
        'id': 'm3', 'authorName': {'simpleText': '@fan'}, 'purchaseAmountText': {'simpleText': '$5.00'},
        'authorPhoto': {'thumbnails': [{'url': 'https://yt4.ggpht.com/fan=s32-c-k', 'width': 32, 'height': 32},
                                       {'url': 'https://yt4.ggpht.com/fan=s64-c-k', 'width': 64, 'height': 64}]},
        'message': {'runs': [{'text': 'Thanks!'}]}}}}}
    runs = [{'text': 'hi '}, {'emoji': {'emojiId': '😀', 'shortcuts': [':grinning:']}},
            {'text': ' '}, {'emoji': {'emojiId': 'UC/x', 'shortcuts': [':channel-wave:'], 'isCustomEmoji': True}}]
    messages, token, wait = livechat.parse(reply([welcome, text_message('@a', runs, 'm2'), paid], 'NEXT', 7000))
    assert messages == [{'id': 'm2', 'author': '@a', 'thumb': '', 'text': 'hi 😀 :channel-wave:', 'amount': ''},
                        {'id': 'm3', 'author': '@fan', 'thumb': 'https://yt4.ggpht.com/fan=s800-c-k',  # Image quality
                         'text': 'Thanks!', 'amount': '$5.00'}]
    assert (token, wait) == ('NEXT', 7.0)


def test_a_read_without_news_still_gives_the_next_token():
    assert livechat.parse(reply((), 'NEXT', 0, kind='timedContinuationData')) == ([], 'NEXT', livechat.DEFAULT_WAIT)


def test_a_chat_that_has_ended_gives_no_token():
    assert livechat.parse(reply([text_message('@a', [{'text': 'bye'}])])) == (
        [{'id': 'm1', 'author': '@a', 'thumb': '', 'text': 'bye', 'amount': ''}], None, 0)
