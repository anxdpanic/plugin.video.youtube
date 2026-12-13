# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""Rating videos for the signed-in account: Rate in a video's context menu, Rate video after watching,
which asks when a video the plugin started stops, once nothing else is playing, and one-press like and
dislike for a skin's player buttons: rate/?v=<id>&status=LIKE (or DISLIKE) gives the video that rating, or
takes it away when the video already has it. While a video plays, overlay.LIKE_PROPERTY holds its rating, so
those buttons can show it.

After playback it only asks about a video that has no rating yet, and only for a single video unless Rate
videos in playlists is on too. The current rating and the like button's own parameters come from the TV
client's watch-next page; the rating is saved through the endpoints the TV app's like button uses."""
import threading

import xbmc
import xbmcgui

from . import http, innertube, kodi, overlay, parser

# (status sent, its label in the dialog, what the notification says once it's saved)
CHOICES = (('LIKE', 30245, 30247), ('DISLIKE', 30246, 30248), ('INDIFFERENT', 30250, 30251))
# Ask once nothing has played for this long, so the dialog never covers a video that's playing: the
# tracked video stops as soon as the next one starts, and a playlist takes a moment to move on.
IDLE_SECONDS = 3
ASKING = threading.Lock()  # one dialog at a time when several videos of a playlist are waiting


def enabled():
    return kodi.setting_bool('rate_after_playback')


def wanted():
    """Whether to ask now that playback stopped: turned on, signed in, and a single video unless playlists
    are rated too (Kodi's video playlist holds the queue a playlist or the Shorts feed plays from)."""
    if not enabled() or not innertube.InnerTube.signed_in():
        return False
    return kodi.setting_bool('rate_playlists') or xbmc.PlayList(xbmc.PLAYLIST_VIDEO).size() < 2


def current(api, video_id):
    """The video's like button for the signed-in account (see parser.like_state), or None when it can't be
    read."""
    try:
        return parser.like_state(api.next(video_id))
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log('no rating for %s: %s' % (video_id, exc))
        return None


def options(status):
    """The choices that change a rating of `status`: like and dislike for an unrated video, and the other
    one plus Remove rating for a rated one."""
    return [choice for choice in CHOICES if choice[0] != status]


def choose(choices):
    """The choice picked in the dialog, or None when it was cancelled."""
    picked = xbmcgui.Dialog().select(kodi.string(30244), [kodi.string(label) for _, label, _ in choices])
    return choices[picked] if picked >= 0 else None


def save(api, video_id, status, params):
    """Send the rating; True when YouTube took it."""
    try:
        api.rate(video_id, status, params)
    except (innertube.InnerTubeError, http.HTTPError) as exc:
        kodi.log_error('could not rate %s: %s' % (video_id, exc))
        return False
    return True


def notify(string_id):
    xbmcgui.Dialog().notification(kodi.ADDON.getAddonInfo('name'), kodi.string(string_id),
                                  xbmcgui.NOTIFICATION_INFO, 2500, False)


def publish(video_id, status):
    """Show the video's rating in overlay.LIKE_PROPERTY, while it is the add-on's video playing."""
    if status and overlay.playing_video() == video_id:
        xbmcgui.Window(10000).setProperty(overlay.LIKE_PROPERTY, status)


def change(api, video_id, state, status):
    """Save `status` as the video's rating and say so; True when YouTube took it."""
    done = next(done for choice, _, done in CHOICES if choice == status)
    if not save(api, video_id, status, state.get(status)):
        notify(30249)
        return False
    publish(video_id, status)
    notify(done)
    return True


def rate(api, video_id, state):
    """Offer the choices that change the video's rating, and save the one picked."""
    choice = choose(options(state['status']))
    if choice:
        change(api, video_id, state, choice[0])


def toggle(video_id, status, api=None):
    """A player's like or dislike button: give the video `status`, or take it away if it has it already."""
    api = api or innertube.InnerTube()
    state = current(api, video_id)
    if not state:
        notify(30252)
        return
    change(api, video_id, state, 'INDIFFERENT' if state['status'] == status else status)


def publish_current(video_id):
    """From the service, once a video of the add-on's plays: read its rating for the player's buttons, in a
    thread of its own (a request to YouTube), when signed in."""
    if innertube.InnerTube.signed_in():
        threading.Thread(target=_publish_current, args=(video_id,), name='youtube-like-status', daemon=True).start()


def _publish_current(video_id):
    state = current(innertube.InnerTube(priority=http.BACKGROUND), video_id)
    if state:
        publish(video_id, state['status'])


def ask(video_id, api=None):
    """After playback: ask for a rating when the video has none yet."""
    api = api or innertube.InnerTube()
    state = current(api, video_id)
    if state and state['status'] == 'INDIFFERENT':
        rate(api, video_id, state)


def from_menu(video_id, api=None):
    """Rate in a video's context menu: change its rating, whatever it is now."""
    api = api or innertube.InnerTube()
    state = current(api, video_id)
    if state:
        rate(api, video_id, state)
    else:
        notify(30252)


def wait_until_idle(monitor=None, player=None):
    """Wait until Kodi has played nothing for IDLE_SECONDS in a row, so a playlist's next video (or one the
    user picked) has had time to start and finish first. False when Kodi is shutting down."""
    monitor = monitor or xbmc.Monitor()
    player = player or xbmc.Player()
    idle = 0
    while idle < IDLE_SECONDS:
        idle = 0 if player.isPlaying() else idle + 1
        if monitor.waitForAbort(1):
            return False
    return True


def ask_when_idle(video_id):
    """Ask about the video once nothing is playing, one video at a time."""
    if not wait_until_idle():
        return
    with ASKING:
        ask(video_id)


def after_playback(video_id):
    """Called by the service when a video the plugin started stops. Asks in its own thread, so the player
    callbacks aren't held up by the wait, the request or the dialog."""
    if wanted():
        threading.Thread(target=ask_when_idle, args=(video_id,), name='youtube-rating', daemon=True).start()
