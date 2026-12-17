import urllib.parse

import xbmc
import xbmcgui

from resources.lib.youtube import history, innertube

PLAYBACK = 'https://s.youtube.com/api/stats/playback?docid=abcdefghijk&ei=E'
WATCHTIME = 'https://s.youtube.com/api/stats/watchtime?docid=abcdefghijk&ei=E'


def resp():
    return {'videoDetails': {'lengthSeconds': '300'},
            'playbackTracking': {'videostatsPlaybackUrl': {'baseUrl': PLAYBACK},
                                 'videostatsWatchtimeUrl': {'baseUrl': WATCHTIME}}}


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def test_tracking_info_needs_both_urls():
    info = history.tracking_info(resp(), 'UA')
    assert info == {'playback': PLAYBACK, 'watchtime': WATCHTIME, 'ua': 'UA', 'length': 300}
    assert history.tracking_info({'playbackTracking': {}}, 'UA') is None


def test_session_reports_playback_then_watchtime_segments(monkeypatch):
    sent = []
    info = history.tracking_info(resp(), 'UA')
    session = history.Session(info, send=lambda url, ua: sent.append(url))
    session.start(10.0)
    first = query(sent[0])
    assert sent[0].startswith('https://s.youtube.com/api/stats/playback?')
    assert first['docid'] == 'abcdefghijk' and first['ver'] == '2' and first['cmt'] == '10.000'
    assert first['len'] == '300' and len(first['cpn']) == 16

    session.update(20.0)  # too soon for a report
    assert len(sent) == 1
    session.seeked(100.0)  # closes 10 -> 20
    session.update(130.0, force=True)
    session.update(None, state='paused', final=True, force=True)
    segments = [query(u) for u in sent[1:]]
    assert [(q['st'], q['et']) for q in segments] == [('10.000', '20.000'), ('100.000', '130.000'),
                                                      ('130.000', '130.000')]
    assert segments[-1]['final'] == '1' and segments[-1]['state'] == 'paused'
    assert all(q['cpn'] == first['cpn'] for q in segments)


def test_tracker_only_reports_the_video_the_plugin_resolved(monkeypatch):
    started = []
    monkeypatch.setattr(history.Session, 'start', lambda self, position: started.append(position))
    monkeypatch.setattr(history.threading, 'Thread', lambda target, args, name: type(
        'T', (), {'daemon': False, 'start': lambda self: target(*args)})())
    looked_up = []

    def stats(video_id):
        looked_up.append(video_id)
        return history.tracking_info(resp(), 'UA')
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    tracker = history.Tracker(stats=stats)

    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'smb://nas/movie.mkv')
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    assert tracker.session is None and looked_up == []
    assert xbmcgui.Window(10000).getProperty(history.PROPERTY) == ''

    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    monkeypatch.setattr(xbmc.Player, 'TIME', 12.0)
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    assert looked_up == ['abcdefghijk'] and started == [12.0] and tracker.session is not None


def test_a_seek_before_the_report_begins_is_where_it_starts(monkeypatch):
    """The service seeks a video to its start time or resume point while the stats addresses are asked for: the
    part skipped went to the account's history as watched."""
    started, begun = [], []
    monkeypatch.setattr(history.Session, 'start', lambda self, position: started.append(position))
    monkeypatch.setattr(history, '_send', lambda url, ua: None)
    monkeypatch.setattr(history.threading, 'Thread', lambda target, args, name: type(
        'T', (), {'daemon': False, 'start': lambda self: begun.append(lambda: target(*args))})())
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    tracker = history.Tracker(stats=lambda video_id: history.tracking_info(resp(), 'UA'))
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    monkeypatch.setattr(xbmc.Player, 'TIME', 0.0)

    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    tracker.onPlayBackSeek(4154200, 4154200)
    begun.pop()()  # the stats addresses arrive
    assert started == [4154.2]

    history.publish('abcdefghijk', path)  # played again, without a seek this time
    tracker.onAVStarted()
    begun.pop()()
    assert started == [4154.2, 0.0]


def _follow(monkeypatch, path):
    """A tracker following the plugin's video at `path`, with the stops it reports."""
    monkeypatch.setattr(history.Tracker, '_begin', lambda self, claimed, position: None)
    stopped = []
    tracker = history.Tracker(stats=lambda video_id: None, stopped=stopped.append)
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    history.publish('abcdefghijk', path)
    tracker.onAVStarted()
    return tracker, stopped


def test_streams_starting_again_do_not_stop_the_video(monkeypatch):
    """Kodi can start a video's streams again while it plays (a seek near the start, a skipped
    segment); that isn't the video stopping, so no rating is asked for."""
    tracker, stopped = _follow(monkeypatch, 'http://127.0.0.1:1/mpd/abcdefghijk.mpd')
    tracker.onAVStarted()
    assert stopped == [] and tracker.playing['video_id'] == 'abcdefghijk'
    tracker.onPlayBackStopped()
    assert stopped == ['abcdefghijk']


def test_the_next_video_stops_the_last_one(monkeypatch):
    tracker, stopped = _follow(monkeypatch, 'http://127.0.0.1:1/mpd/abcdefghijk.mpd')
    nxt = 'http://127.0.0.1:1/mpd/bcdefghijkl.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', nxt)
    history.publish('bcdefghijkl', nxt)
    tracker.onAVStarted()
    assert stopped == ['abcdefghijk'] and tracker.playing['video_id'] == 'bcdefghijkl'


def test_something_else_playing_stops_the_video(monkeypatch):
    tracker, stopped = _follow(monkeypatch, 'http://127.0.0.1:1/mpd/abcdefghijk.mpd')
    monkeypatch.setattr(xbmc.Player, 'PLAYING', 'smb://nas/movie.mkv')
    tracker.onAVStarted()
    assert stopped == ['abcdefghijk'] and tracker.playing is None


def test_progress_counts_as_watched_past_the_threshold_or_at_the_end():
    assert history.Progress(300.0, 250.0).watched()  # 83% with the default 80
    assert not history.Progress(300.0, 200.0).watched()
    assert not history.Progress(0.0, 200.0).watched()  # length unknown
    ended = history.Progress(300.0, 10.0)
    ended.ended = True
    assert ended.watched()


def test_tracker_reports_videos_played_from_watch_later_once_watched(monkeypatch):
    monkeypatch.setattr(history.threading, 'Thread', lambda target, args, name: type(
        'T', (), {'daemon': False, 'start': lambda self: None})())
    watched = []
    tracker = history.Tracker(stats=lambda video_id: None, watched=lambda *args: watched.append(args))
    path = 'http://127.0.0.1:1/mpd/abcdefghijk.mpd'
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    monkeypatch.setattr(xbmc.Player, 'TOTAL', 300.0)

    def play_to(position, watch_later=True, ended=False):
        monkeypatch.setattr(xbmc.Player, 'TIME', 0.0)
        history.publish('abcdefghijk', path, watch_later=watch_later)
        tracker.onAVStarted()
        monkeypatch.setattr(xbmc.Player, 'TIME', position)
        tracker.tick()
        if ended:
            tracker.onPlayBackEnded()
        else:
            tracker.onPlayBackStopped()

    play_to(100.0)  # stopped a third of the way in
    play_to(290.0, watch_later=False)  # watched, but not played from Watch later
    assert watched == []
    play_to(290.0)
    play_to(50.0, ended=True)  # Kodi ended it (played to the end)
    play_to(290.0, watch_later='check')  # played from elsewhere, to be looked up in Watch later
    assert watched == [('abcdefghijk', True), ('abcdefghijk', True), ('abcdefghijk', 'check')]


# The TV player's answer when YouTube won't give an account stats URLs (seen in a report, 2026-11-29).
REFUSED = {'playabilityStatus': {
    'status': 'UNPLAYABLE', 'reason': 'The page needs to be reloaded.',
    'errorScreen': {'playerErrorMessageRenderer': {'subreason': {'simpleText': 'The YouTube app needs to restart.'}}}}}


def test_refusal_names_the_status_and_reason():
    assert history.refusal(REFUSED) == 'UNPLAYABLE (The page needs to be reloaded.)'
    assert history.refusal(None) == 'None (None)'


def test_refusal_detail_gives_the_status_as_sent_cut_short(monkeypatch):
    detail = history.refusal_detail(REFUSED)
    assert '"status":"UNPLAYABLE"' in detail and 'The YouTube app needs to restart.' in detail
    assert history.refusal_detail(None) == '{}'
    monkeypatch.setattr(history, 'DETAIL_LIMIT', 20)
    assert history.refusal_detail(REFUSED) == detail[:20]


def test_account_stats_logs_why_there_are_none(monkeypatch):
    logged = []
    monkeypatch.setattr(history.kodi, 'log', logged.append)
    monkeypatch.setattr(history.innertube.InnerTube, 'player_tracking', lambda self, video_id: REFUSED)
    assert history._account_stats('abcdefghijk') is None
    tube = history.innertube.InnerTube()
    assert logged == ['no history stats for abcdefghijk: the TV player gave '
                      'UNPLAYABLE (The page needs to be reloaded.), '
                      'asked as tv_history (%s-%s); playabilityStatus: %s'
                      % (tube.hl, tube.gl, history.refusal_detail(REFUSED))]

    logged.clear()
    monkeypatch.setattr(history.innertube.InnerTube, 'player_tracking', lambda self, video_id: resp())
    assert history._account_stats('abcdefghijk')['length'] == 300
    assert logged == []


def test_stats_addresses_are_asked_for_and_reported_as_the_history_client(monkeypatch):
    asked = []

    def post(self, endpoint, body, client, *args, **kwargs):
        asked.append((endpoint, body['videoId'], client))
        return resp()
    monkeypatch.setattr(innertube.InnerTube, '_post', post)
    info = history._account_stats('abcdefghijk')
    (endpoint, video_id, client), = asked
    assert (endpoint, video_id) == ('player', 'abcdefghijk')
    assert client['context']['clientName'] == 'TVHTML5' and client['context']['clientVersion'] == '5.20260707'
    assert client['context']['deviceMake'] == 'Samsung' and 'Tizen' in client['ua']
    assert innertube._client_headers(client)['X-YouTube-Client-Version'] == '5.20260707'
    assert info['ua'] == client['ua']
    # every other TV request stays as it was
    assert innertube.TV['context']['clientVersion'].startswith('7.') and 'deviceMake' not in innertube.TV['context']
