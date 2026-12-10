import json
import os
import pickle
import sqlite3

import xbmcgui

from resources.lib.youtube import favourites, localsubs, router, v7bookmarks

CHANNEL = 'UCaaaaaaaaaaaaaaaaaaaaaa'
OTHER = 'UCbbbbbbbbbbbbbbbbbbbbbb'


def item(item_type, **data):
    """A version 7 item as it kept it: its JSON, {"type", "data"}."""
    return json.dumps({'type': item_type, 'data': data})


def bookmarks_file(folder, rows):
    """A version 7 bookmarks.sqlite in `folder` holding rows [(key, value)], each value pickled as version 7 did."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, v7bookmarks.FILE)
    connection = sqlite3.connect(path)
    connection.execute('CREATE TABLE storage_v2 (key TEXT PRIMARY KEY, timestamp REAL, value BLOB, size INTEGER)')
    for key, value in rows:
        blob = pickle.dumps(value, protocol=-1)
        connection.execute('INSERT INTO storage_v2 VALUES (?, ?, ?, ?)', (key, 1.0, sqlite3.Binary(blob), len(blob)))
    connection.commit()
    connection.close()
    return path


ROWS = [
    ('vvvvvvvvvvv', item('VideoItem', _name='A video', _video_id='vvvvvvvvvvv', _image='https://i.ytimg.com/vi/v.jpg',
                         _channel_id=CHANNEL)),
    ('PLlist', item('DirectoryItem', _name='A playlist', _playlist_id='PLlist', _channel_id=CHANNEL)),
    (CHANNEL, item('DirectoryItem', _name='A channel', _channel_id=CHANNEL)),
    (OTHER, 'None'),  # a channel bookmark not filled in yet: its id only in the key
    ('custom.abc', item('BookmarkItem', _name='Custom', _uri='plugin://plugin.video.youtube/')),
]


def test_each_kind_of_bookmark_goes_where_it_belongs(tmp_path):
    path = bookmarks_file(str(tmp_path / 'account'), ROWS)
    channels, entries = v7bookmarks.collect([path])
    assert sorted(channels, key=lambda c: c['id']) == [{'id': CHANNEL, 'title': 'A channel'},
                                                        {'id': OTHER, 'title': OTHER}]
    assert [(e['kind'], e['id'], e['title']) for e in entries] == [('video', 'vvvvvvvvvvv', 'A video'),
                                                                     ('playlist', 'PLlist', 'A playlist')]
    assert entries[0]['thumb'] == 'https://i.ytimg.com/vi/v.jpg' and entries[0]['channel_id'] == CHANNEL


def test_bookmarks_from_every_account_are_found_and_counted_once(tmp_path):
    bookmarks_file(str(tmp_path / 'one'), ROWS[:3])
    bookmarks_file(str(tmp_path / 'two'), ROWS[:1] + [(CHANNEL, 'None')])
    paths = v7bookmarks.files(str(tmp_path))
    assert len(paths) == 2
    channels, entries = v7bookmarks.collect(paths)
    assert channels == [{'id': CHANNEL, 'title': 'A channel'}]  # the named copy wins
    assert len(entries) == 2


def test_a_value_that_would_run_code_is_refused(tmp_path):
    class Evil:
        def __reduce__(self):
            return (os.getcwd, ())

    path = bookmarks_file(str(tmp_path / 'account'), [('evil', Evil())] + ROWS[:1])
    assert [key for key, _ in v7bookmarks.rows(path)] == ['vvvvvvvvvvv'] and \
        v7bookmarks.rows(path)[0][1] == ROWS[0][1]


def test_the_import_adds_channels_and_favourites_once_and_says_so(tmp_path):
    path = bookmarks_file(str(tmp_path / 'account'), ROWS)
    del xbmcgui.NOTIFICATIONS[:]
    assert router.import_v7_bookmarks([path]) == (2, 2)
    assert {c['id'] for c in localsubs.channels()} == {CHANNEL, OTHER}
    assert [e['id'] for e in favourites.entries()] == ['vvvvvvvvvvv', 'PLlist']  # in version 7's order
    assert 'str30391' in str(xbmcgui.NOTIFICATIONS)
    assert router.import_v7_bookmarks([path]) == (0, 0)  # again: nothing new


def test_no_version_7_bookmarks_says_so():
    del xbmcgui.NOTIFICATIONS[:]
    assert router.import_v7_bookmarks([]) == (0, 0)
    assert 'str30390' in str(xbmcgui.NOTIFICATIONS)


def test_a_file_that_isnt_version_7s_says_so(tmp_path):
    path = str(tmp_path / v7bookmarks.FILE)
    with open(path, 'wb') as handle:
        handle.write(b'not a database')
    del xbmcgui.NOTIFICATIONS[:]
    assert router.import_v7_bookmarks([path]) == (0, 0)
    assert 'str30392' in str(xbmcgui.NOTIFICATIONS)
