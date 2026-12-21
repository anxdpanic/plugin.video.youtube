"""A video's facts as properties for skins (#1744): in listings, on the TV interface's tiles, and for the playing
video as Home window properties."""
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.youtube import descriptions, overlay, parser, router

KNOWN = {'s': '1.2M subscribers', 'l': '4567', 't': '3 days ago', 'p': '2026-12-17'}


def tile(views=23710451, published='2 days ago', subscribers=''):
    item = parser._item_base('video', 'A video', '', {'type': 'video', 'video_id': 'abcdefghijk'})
    item.update(id='abcdefghijk', views=views, published=published, subscribers=subscribers, duration=100)
    return item


def test_a_tile_gives_its_views_and_age_and_the_watch_page_the_rest():
    assert router.fact_properties(tile(), KNOWN) == {
        'subscribers': '1.2M subscribers', 'views': '23,710,451', 'likes': '4,567', 'published': '2 days ago',
        'upload_date': '17/12/2026'}


def test_the_upload_date_follows_kodis_regional_settings(monkeypatch):
    import xbmc
    monkeypatch.setitem(xbmc.REGION, 'dateshort', '%m/%d/%Y')
    assert router.localized_date('2026-12-17') == '12/17/2026'
    assert router.localized_date('17 Dec 2026') == '17 Dec 2026'  # not an ISO date: kept as it is
    assert router.localized_date(None) is None


def test_facts_not_known_are_left_out():
    assert router.fact_properties(tile(views=0, published=''), None) == {}
    assert router.fact_properties(tile(views=0, published=''), {'p': '2026-12-17'}) == {
        'published': '2026-12-17', 'upload_date': '17/12/2026'}


def test_every_fact_is_one_skins_are_told_of():
    assert set(router.fact_properties(tile(), KNOWN)) == set(overlay.FACTS)


def test_listed_videos_carry_their_facts():
    descriptions.Descriptions().remember('abcdefghijk', 'About it', '2026-12-17', {'s': '1.2M subscribers', 'l': '89'})
    router.Plugin(['plugin://plugin.video.youtube/browse/', '1', '?id=FEtopics'])._render_items([tile()])
    li = xbmcplugin.ITEMS[0][1]
    assert li.getProperty('views') == '23,710,451' and li.getProperty('likes') == '89'
    assert li.getProperty('subscribers') == '1.2M subscribers' and li.getProperty('upload_date') == '17/12/2026'


def test_the_tv_interfaces_tiles_carry_their_facts():
    from resources.lib.youtube.tv import items
    li = items.video_tile(tile(), KNOWN, 80)
    assert li.getProperty('views') == '23,710,451' and li.getProperty('published') == '2 days ago'


def test_the_playing_video_takes_its_details_first_and_the_watch_page_for_the_rest():
    info = {'views': 1234, 'likes': '', 'subscribers': '', 'published': '', 'date': ''}
    assert router.playing_fact_properties(info, KNOWN) == {
        'subscribers': '1.2M subscribers', 'views': '1,234', 'likes': '4,567', 'published': '3 days ago',
        'upload_date': '17/12/2026'}


def test_the_service_sets_the_playing_videos_facts_on_the_home_window_and_clears_them(monkeypatch):
    home = xbmcgui.Window(10000)
    path = 'http://127.0.0.1:61152/mpd/abcdefghijk.mpd'
    overlay.expect('abcdefghijk', path, facts={'views': '1,234', 'likes': '56'})
    monkeypatch.setattr(xbmc.Player, 'PLAYING', path)
    player = overlay.NowPlaying()
    player.onAVStarted()
    assert home.getProperty('plugin.video.youtube.views') == '1,234'
    assert home.getProperty('plugin.video.youtube.likes') == '56'
    assert home.getProperty('plugin.video.youtube.subscribers') == ''
    player.onPlayBackStopped()
    assert all(not home.getProperty(overlay.FACT_PROPERTY % name) for name in overlay.FACTS)
