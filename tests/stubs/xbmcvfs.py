"""Stand-in for Kodi's xbmcvfs module: special:// paths map into a temporary folder."""
import os
import tempfile

ROOT = os.path.join(tempfile.gettempdir(), 'youtube-tests')


def translatePath(path):  # noqa: N802 (Kodi API name)
    if path.startswith('special://'):
        return os.path.join(ROOT, path[len('special://'):])
    return path


class File:
    def __init__(self, path, mode='r'):
        self._path = translatePath(path)

    def readBytes(self, count=0):  # noqa: N802
        with open(self._path, 'rb') as handle:
            return bytearray(handle.read())

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
