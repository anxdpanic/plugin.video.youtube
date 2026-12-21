"""Minimal stand-in for Kodi's xbmc module, enough to import and exercise the add-on in tests."""
LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR = 0, 1, 2, 3
ISO_639_1, ISO_639_2, ENGLISH_NAME = 0, 1, 2
PLAYLIST_VIDEO = 1
PLAYLIST_SIZE = {}  # {'size': n} makes every PlayList report n items

LOG = []
BUILTINS = []


def log(msg, level=LOGDEBUG):
    LOG.append((level, msg))


def getLanguage(fmt=ENGLISH_NAME, region=False):  # noqa: N802 (Kodi API name)
    return 'en-gb' if region else 'en'


INFO_LABELS = {}


def getInfoLabel(label):  # noqa: N802
    return INFO_LABELS.get(label, '')


def executebuiltin(command, wait=False):
    BUILTINS.append(command)


RPC = []  # the JSON-RPC requests sent, decoded
# method -> result to answer with: Kodi's own players only, unless a test adds some
RPC_REPLIES = {'Player.GetPlayers': [{'name': 'VideoPlayer', 'type': 'video', 'playsvideo': True}]}


def executeJSONRPC(request):  # noqa: N802
    import json
    call = json.loads(request)
    RPC.append(call)
    return json.dumps({'jsonrpc': '2.0', 'id': call.get('id'), 'result': RPC_REPLIES.get(call['method'], 'OK')})


CONDITIONS = {'Window.IsMedia': True}  # browsed in the Videos window unless a test says otherwise


# Kodi's regional settings, as en_GB has them.
REGION = {'dateshort': '%d/%m/%Y', 'datelong': '%A, %d %B %Y', 'time': '%H:%M:%S'}


def getRegion(id):  # noqa: N802, A002 (Kodi API names)
    return REGION[id]


def getCondVisibility(condition):  # noqa: N802
    # A control shows unless a test says otherwise.
    return CONDITIONS.get(condition, condition.startswith('Control.IsVisible('))


SLEPT = []  # each sleep's milliseconds


def sleep(milliseconds):
    SLEPT.append(milliseconds)


# Kodi's own strings, worded as Kodi 21 ships them.
LOCALIZED = {222: 'Cancel', 12021: 'Play from beginning', 12022: 'Resume from {0:s}'}


def getLocalizedString(string_id):  # noqa: N802
    return LOCALIZED.get(string_id, '')


class Monitor:
    def abortRequested(self):  # noqa: N802
        return False

    def waitForAbort(self, timeout=0):  # noqa: N802
        return True


class PlayList:
    def __init__(self, playlist_id):
        self.items = []

    def clear(self):
        self.items = []

    def add(self, url, listitem=None):
        self.items.append((url, listitem))

    def size(self):
        return PLAYLIST_SIZE.get('size', len(self.items))


class Player:
    PLAYING = ''  # file the stub reports as playing
    ITEM = None  # the item it plays (an xbmcgui.ListItem): what Kodi was asked to play, see getPlayingItem
    AUDIO_ONLY = False  # playing sound without video, as an audio-only manifest does
    TIME = 0.0
    TOTAL = 0.0
    SEEKS = []
    PLAYED = []
    START_POSITIONS = []

    def play(self, item=None, listitem=None, windowed=False, startpos=-1):
        Player.PLAYED.append(item)
        Player.START_POSITIONS.append(startpos)

    def isPlayingVideo(self):  # noqa: N802
        return bool(Player.PLAYING) and not Player.AUDIO_ONLY

    def isPlaying(self):  # noqa: N802
        return bool(Player.PLAYING)

    def getPlayingFile(self):  # noqa: N802
        return Player.PLAYING

    def getPlayingItem(self):  # noqa: N802
        if Player.ITEM is None:
            raise RuntimeError('Kodi is not playing any item')
        return Player.ITEM

    def getTime(self):  # noqa: N802
        return Player.TIME

    def getTotalTime(self):  # noqa: N802
        return Player.TOTAL

    def seekTime(self, seconds):  # noqa: N802
        Player.SEEKS.append(seconds)
