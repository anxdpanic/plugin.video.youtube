# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV interface: YouTube's TV layout in a window of its own, built on the plugin's pages and playback."""


def open_window():
    from .. import related
    from . import skin
    from .window import TVWindow

    state = None
    while True:
        columns = skin.columns_setting()
        window = TVWindow(skin.XML_NAME, skin.prepare(columns), 'Default', '1080i')
        window.columns = columns
        if state:
            window.adopt(state)
        related.set_tv_open(True)  # the service leaves related videos after playback to this window
        try:
            window.doModal()
        finally:
            related.set_tv_open(False)
        state = window.handover  # the tile count changed while it was open: the same place, laid out anew
        del window
        if not state:
            break
