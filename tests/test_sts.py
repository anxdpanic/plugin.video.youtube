from resources.lib.youtube import http, sts

TV_PAGE = b'<script src="/s/player/05692067/tv-player-ias.vflset/tv-player-ias.js" nonce="x"></script>'
TCL_SCRIPT = b'var a=1;h.Mb={signatureTimestamp:20788001,cpn:"x"};var sts=20788;'


def pages(monkeypatch, *bodies):
    """Make http.request answer with each body (or raise each exception) in turn; returns the URLs asked for."""
    asked = []
    pending = list(bodies)

    def request(url, headers=None, **kwargs):
        asked.append((url, headers.get('User-Agent')))
        body = pending.pop(0)
        if isinstance(body, Exception):
            raise body
        return 200, body

    monkeypatch.setattr(http, 'request', request)
    return asked


def test_reads_the_tcl_players_8_digit_timestamp_as_the_tv(monkeypatch):
    asked = pages(monkeypatch, TV_PAGE, TCL_SCRIPT)
    assert sts.tv_signature_timestamp('TV UA') == 20788001
    assert asked == [('https://www.youtube.com/tv', 'TV UA'),
                     ('https://www.youtube.com/s/player/05692067/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js',
                      'TV UA')]


def test_gives_the_tcl_players_address_with_its_timestamp(monkeypatch):
    pages(monkeypatch, TV_PAGE, TCL_SCRIPT)
    assert sts.tv_player('TV UA') == (
        'https://www.youtube.com/s/player/05692067/tv-player-ias-tcl.vflset/tv-player-ias-tcl.js', 20788001)
    asked = pages(monkeypatch)
    assert sts.tv_player('TV UA')[1] == 20788001 and asked == []


def test_the_players_address_outlives_the_pages(monkeypatch):
    # Cache.prune(0) runs whenever the account's lists change and after every video (History): the player's
    # address isn't a page, and read again, YouTube may name another version for inputstream.sabr to prepare.
    from resources.lib.youtube import kodi
    pages(monkeypatch, TV_PAGE, TCL_SCRIPT)
    sts.tv_player('TV UA')
    kodi.Cache.set('page', {'a': 1})
    kodi.Cache.prune(0)
    assert kodi.Cache.get('page', 3600) is None
    asked = pages(monkeypatch)
    assert sts.tv_player('TV UA')[1] == 20788001 and asked == []


def test_no_player_when_it_cant_be_read(monkeypatch):
    pages(monkeypatch, http.HTTPError(0, b'', sts.TV_PAGE))
    assert sts.tv_player('TV UA') == (None, None)


def test_keeps_the_timestamp_for_a_day(monkeypatch):
    pages(monkeypatch, TV_PAGE, TCL_SCRIPT)
    sts.tv_signature_timestamp('TV UA')
    asked = pages(monkeypatch)
    assert sts.tv_signature_timestamp('TV UA') == 20788001 and asked == []


def test_none_when_it_cant_be_read(monkeypatch):
    pages(monkeypatch, http.HTTPError(0, b'', sts.TV_PAGE))
    assert sts.tv_signature_timestamp('TV UA') is None
    pages(monkeypatch, b'<html>no player here</html>')
    assert sts.tv_signature_timestamp('TV UA') is None
    pages(monkeypatch, TV_PAGE, b'var sts=20788;')  # only a 5-digit one: not what's needed, and not kept
    assert sts.tv_signature_timestamp('TV UA') is None
    asked = pages(monkeypatch, TV_PAGE, TCL_SCRIPT)
    assert sts.tv_signature_timestamp('TV UA') == 20788001 and len(asked) == 2
