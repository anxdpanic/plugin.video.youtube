"""16:9 pictures for videos YouTube lists with a 4:3 one (see widescreen)."""
import pytest
import xbmcgui

from resources.lib.youtube import http, parser, widescreen

LETTERBOXED = 'https://i.ytimg.com/vi/abcdefghijk/sddefault.jpg'


@pytest.fixture
def service_port():
    xbmcgui.Window(10000).setProperty(http.PORT_PROPERTY, '61152')
    yield
    xbmcgui.Window(10000).clearProperty(http.PORT_PROPERTY)


def test_a_4_3_picture_is_left_to_the_service(service_port):
    for name in ('sddefault.jpg', 'hqdefault.jpg', 'hqdefault.webp', 'sddefault.jpg?v=6aff0d94',
                 'sddefault_custom_1.jpg?sqp=CMzy6dgG&rs=AOn4CLD3'):
        url = 'https://i.ytimg.com/vi/abcdefghijk/' + name
        assert parser.best_thumb([{'url': url, 'width': 640, 'height': 480}]) == \
            'http://127.0.0.1:61152/widescreen/abcdefghijk'


def test_other_pictures_are_left_as_they_are(service_port):
    for url in ('https://i.ytimg.com/vi/abcdefghijk/hq720.jpg',
                'https://i.ytimg.com/vi/abcdefghijk/hq720_custom_1.jpg?sqp=CPDw1dgG-oaymwEVCIAFEOgC&rs=A',
                'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg?sqp=-oaymwExCOADEI4C&rs=A',
                'https://i.ytimg.com/vi/abcdefghijk/hqdefault_custom_2.jpg?sqp=CKSKiNgG-oaymwEVCOADEI4C&rs=A',
                'https://yt3.ggpht.com/abc=s800'):
        assert widescreen.address(url) == url


def test_without_the_service_the_4_3_picture_stays():
    assert widescreen.address(LETTERBOXED) == LETTERBOXED


def asked(monkeypatch, error=None):
    """The addresses widescreen.picture asks about, answering each with `error` (an HTTP status) or OK."""
    urls = []

    def request(url, **kwargs):
        urls.append((url, kwargs.get('method')))
        if error is not None:
            raise http.HTTPError(error, url=url)
        return 200, b''
    monkeypatch.setattr(widescreen.http, 'request', request)
    return urls


def test_hq720_when_youtube_has_it(monkeypatch):
    urls = asked(monkeypatch)
    assert widescreen.picture('abcdefghijk') == 'https://i.ytimg.com/vi/abcdefghijk/hq720.jpg'
    assert urls == [('https://i.ytimg.com/vi/abcdefghijk/hq720.jpg', 'HEAD')]


def test_mqdefault_when_it_doesnt(monkeypatch):
    asked(monkeypatch, error=404)
    assert widescreen.picture('abcdefghijk') == 'https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg'


def test_mqdefault_when_youtube_cant_be_asked(monkeypatch):
    asked(monkeypatch, error=0)
    assert widescreen.picture('abcdefghijk') == 'https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg'
