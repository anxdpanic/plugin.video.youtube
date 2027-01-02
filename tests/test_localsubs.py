import io
import zipfile

import pytest
import xbmc
import xbmcgui
import xbmcplugin

from resources.lib.youtube import art, kodi, localsubs, parser, router

A = 'UC' + 'a' * 22
B = 'UC' + 'b' * 22
C = 'UC' + 'c' * 22

# As Takeout writes it: no BOM, a header in the account's language, a title with a comma quoted.
CSV = ('Channel Id,Channel Url,Channel Title\n'
       '%s,http://www.youtube.com/channel/%s,Zed\n'
       '%s,http://www.youtube.com/channel/%s,"Alpha, the channel"\n'
       '\n' % (A, A, B, B))


def takeout_zip(csv_text, name='Takeout/YouTube and YouTube Music/subscriptions/subscriptions.csv'):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('Takeout/archive_browser.html', '<html></html>')
        archive.writestr(name, csv_text)
    return data.getvalue()


def run(path, query=''):
    return router.Plugin(['plugin://plugin.video.youtube/' + path, '1', query])


def test_reads_the_channels_of_a_takeout_csv():
    assert localsubs.from_csv(CSV) == [{'id': A, 'title': 'Zed'}, {'id': B, 'title': 'Alpha, the channel'}]


def test_reads_a_csv_whatever_language_its_header_is_in():
    german = CSV.replace('Channel Id,Channel Url,Channel Title', 'Kanal-ID,Kanal-URL,Kanaltitel')
    assert [c['id'] for c in localsubs.from_csv(german)] == [A, B]


def test_reads_the_csv_inside_a_takeout_zip_whatever_its_folders_are_called():
    data = takeout_zip(CSV, 'Takeout/YouTube et YouTube Music/abonnements/abonnements.csv')
    assert [c['id'] for c in localsubs.from_export(data)] == [A, B]


def test_reads_a_csv_given_as_bytes_with_a_bom():
    assert [c['id'] for c in localsubs.from_export(b'\xef\xbb\xbf' + CSV.encode())] == [A, B]


def test_a_text_file_that_is_not_an_export_has_no_channels():
    assert localsubs.from_export(b'not, a, takeout\n') == []


def test_a_binary_file_that_is_not_a_zip_is_an_error():
    with pytest.raises(localsubs.ExportError):
        localsubs.from_export(b'\x00\x01 not a takeout')


def test_an_empty_file_is_an_error(tmp_path):
    path = tmp_path / 'empty.csv'
    path.write_bytes(b'')
    with pytest.raises(localsubs.ExportError):
        localsubs.read_export(str(path))


def test_adding_keeps_channels_already_there_and_lists_them_by_name():
    assert localsubs.add([{'id': A, 'title': 'Zed'}]) == 1
    assert localsubs.add(localsubs.from_csv(CSV)) == 1  # A is there already
    assert localsubs.channels() == [{'id': B, 'title': 'Alpha, the channel'}, {'id': A, 'title': 'Zed'}]
    localsubs.remove(A)
    assert localsubs.ids() == {B}


def test_import_adds_the_chosen_export_and_says_how_many(monkeypatch, tmp_path, english):
    english(30287)
    path = tmp_path / 'takeout.zip'
    path.write_bytes(takeout_zip(CSV))
    monkeypatch.setattr(xbmcgui.Dialog, 'browse', lambda self, *args, **kwargs: str(path))
    builtins = []
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda command, wait=False: builtins.append(command))
    run('local/import/').dispatch()
    assert localsubs.ids() == {A, B}
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'Added 2 channels'
    assert builtins == ['Container.Refresh']


def test_import_of_a_file_with_nothing_new_says_so(monkeypatch, tmp_path, english):
    english(30288)
    localsubs.add(localsubs.from_csv(CSV))
    path = tmp_path / 'subscriptions.csv'
    path.write_text(CSV, encoding='utf-8')
    monkeypatch.setattr(xbmcgui.Dialog, 'browse', lambda self, *args, **kwargs: str(path))
    run('local/import/').dispatch()
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'No new channels in that file.'


def test_the_list_has_import_new_feed_and_new_uploads_first_then_each_channel_with_its_avatar(monkeypatch, english):
    english(30284, 30291, 30204)
    localsubs.add(localsubs.from_csv(CSV))
    art.Banners().remember(A, 'https://yt3/banner-a', 'https://yt3/avatar-a')
    run('local/').dispatch()
    labels = [li.label for _, li, _ in xbmcplugin.ITEMS]
    assert labels == ['[B]Import subscriptions[/B]', '[B]str30421[/B]', '[B]New uploads[/B]', 'Alpha, the channel',
                      'Zed']
    urls = [url for url, _, _ in xbmcplugin.ITEMS]
    assert urls[0] == router.url_for('local/import') and urls[1] == router.url_for('local/feeds/new')
    assert urls[2] == router.url_for('local/feed') and urls[4] == router.url_for('browse', id=A, title='Zed')
    zed = xbmcplugin.ITEMS[4][1]
    assert zed.art['thumb'] == 'https://yt3/avatar-a'
    assert ('Remove from local subscriptions',
            'RunPlugin(%s)' % router.url_for('local/remove', id=A, name='Zed')) in zed.context_menu


def test_with_the_service_the_list_leaves_avatars_to_be_looked_up_as_kodi_draws_them(monkeypatch):
    monkeypatch.setattr(art.Banners, 'look_up_avatar', lambda self, *args: pytest.fail('looked up ahead'))
    xbmcgui.Window(10000).setProperty('youtube.port', '61152')
    localsubs.add(localsubs.from_csv(CSV))
    run('local/').dispatch()
    assert [li.art['thumb'] for _, li, _ in xbmcplugin.ITEMS[3:]] == [
        'http://127.0.0.1:61152/avatar/' + B, 'http://127.0.0.1:61152/avatar/' + A]


def test_a_video_menu_offers_its_channel_for_the_local_subscriptions(english):
    english(30290, 30291)
    item = parser._item_base('video', 'V', '', {'type': 'video', 'video_id': 'vvvvvvvvvvv'})
    item.update(channel='Chan', channel_id=C)
    labels = [label for label, _ in router._video_menu(item, 'vvvvvvvvvvv', C, local=set())]
    assert 'Add to local subscriptions' in labels
    labels = [label for label, _ in router._video_menu(item, 'vvvvvvvvvvv', C, local={C})]
    assert 'Remove from local subscriptions' in labels


def test_add_and_remove_from_the_menus(monkeypatch, english):
    english(30292)
    run('local/add/', '?id=%s&name=Chan' % C).dispatch()
    assert localsubs.channels() == [{'id': C, 'title': 'Chan'}]
    assert xbmcgui.NOTIFICATIONS[-1][1] == 'Added Chan to local subscriptions.'
    run('local/remove/', '?id=%s&name=Chan' % C).dispatch()  # asked, and the answer was No
    assert localsubs.ids() == {C}
    monkeypatch.setattr(xbmcgui.Dialog, 'yesno', lambda self, heading, message, **kwargs: True)
    run('local/remove/', '?id=%s&name=Chan' % C).dispatch()
    assert localsubs.ids() == set()


def test_the_main_menu_lists_local_subscriptions(monkeypatch, english):
    english(30283)
    monkeypatch.setattr(router.Plugin, 'guide', lambda self: [])
    run('').dispatch()
    assert (router.url_for('local'), 'Local subscriptions') in [(url, li.label) for url, li, _ in xbmcplugin.ITEMS]


def test_channel_avatar_is_read_from_the_about_page():
    resp = {'header': {'c4TabbedHeaderRenderer': {
        'avatar': {'thumbnails': [{'url': 'https://yt3/s88', 'width': 88, 'height': 88},
                                  {'url': 'https://yt3/s176', 'width': 176, 'height': 176}]}}}}
    assert parser.channel_avatar(resp) == parser.larger_art('https://yt3/s176')


def test_remembering_a_banner_keeps_the_avatar_known():
    art.Banners().remember(A, 'https://yt3/old', 'https://yt3/avatar')
    art.Banners().remember(A, 'https://yt3/new')
    assert art.Banners().look_up_avatar(A, fetch=lambda c: pytest.fail('looked up again')) == 'https://yt3/avatar'
    assert kodi.load_json(art.STORE)[A]['url'] == 'https://yt3/new'


def test_an_avatar_remembered_without_one_is_looked_up_once():
    art.Banners().remember(A, 'https://yt3/banner')  # remembered before avatars were kept
    asked = []
    fetch = lambda c: asked.append(c) or {'banner': 'https://yt3/banner', 'avatar': 'https://yt3/avatar'}  # noqa: E731
    assert art.Banners().look_up_avatar(A, fetch) == 'https://yt3/avatar'
    assert art.Banners().look_up_avatar(A, fetch) == 'https://yt3/avatar'
    assert asked == [A]


def test_tv_local_screen_has_import_and_new_uploads_then_channels_in_rows():
    from resources.lib.youtube.tv import model, window

    no_channels = window.TVWindow()._local_rows()[0].items
    assert [i['target']['type'] for i in no_channels] == ['import_local', 'new_feed']
    for index in range(model.GRID_COLUMNS + 1):
        localsubs.add([{'id': 'UC%022d' % index, 'title': 'Channel %02d' % index}])
    rows = window.TVWindow()._local_rows()
    assert [i['target']['type'] for i in rows[0].items] == ['import_local', 'new_feed', 'local_feed']
    assert [len(r.items) for r in rows[1:]] == [model.GRID_COLUMNS, 1]
    assert rows[1].avatars and rows[1].items[0]['target'] == {'type': 'browse', 'browse_id': 'UC%022d' % 0}


def test_zip_import_enforces_csv_count_and_uncompressed_byte_limits(monkeypatch):
    many = io.BytesIO()
    with zipfile.ZipFile(many, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for index in range(localsubs.MAX_ZIP_CSVS + 1):
            archive.writestr('Takeout/sub_%d.csv' % index, 'Channel Id,Channel Url,Channel Title\n')
    with pytest.raises(localsubs.ExportError, match='too many CSV'):
        localsubs.from_zip(many.getvalue())

    monkeypatch.setattr(localsubs, 'MAX_ZIP_BYTES', 2048)
    exact = io.BytesIO()
    with zipfile.ZipFile(exact, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Takeout/exact.csv', b'A' * 2048)
    assert localsubs.from_zip(exact.getvalue()) == []

    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Takeout/bomb.csv', b'A' * (1024 * 1024))
    with pytest.raises(localsubs.ExportError, match='maximum uncompressed size'):
        localsubs.from_zip(bomb.getvalue())
