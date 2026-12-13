# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 plugin.video.youtube
"""The TV window's layout, made to work with any skin.

A script's window uses the current skin's fonts, and skins name their fonts differently: only font13 is
common to all. So the layout is a template (resources/tv/youtube-tv.xml) with a role in place of each font,
and before the window opens each role gets the skin's font named youtube_<role> if it defines one, else the
current skin's font closest in size and weight. Colours are roles too (@color:<role>:<AARRGGBB>@): the skin's
colour named youtube_<role> if it defines one, else the template's. The result is
written to Kodi's temp folder, which Kodi then loads the window from."""
import json
import os
import re
import xml.etree.ElementTree as ET

import xbmc
import xbmcvfs

from .. import kodi

TEMPLATE = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', 'youtube-tv.xml')
MEDIA = os.path.join(kodi.ADDON_PATH, 'resources', 'tv', 'media')
WINDOW_DIR = os.path.join(kodi.TEMP_DIR, 'tv')  # Kodi looks for <dir>/resources/skins/Default/1080i/<file>
XML_NAME = 'youtube-tv.xml'
FALLBACK = 'font13'

# role -> (size at 1080 lines, bold)
ROLES = {
    'hero_title': (50, True),
    'hero_plot': (27, False),
    'screen_title': (27, True),
    'row_title': (33, True),
    'tile_title': (25, False),
    'tile_meta': (23, False),
    'rail': (30, False),
    'badge': (20, True),
}
# How many tiles a row shows (the setting tv_columns); the next tile peeks in at the right edge.
COLUMNS = (3, 4, 5)
DEFAULT_COLUMNS = 4
ROW_LEFT = 160      # where the rows start; a tile's picture sits PAD in, in line with the titles above
ROW_RIGHT = 1920
PAD = 20
PEEK = 60           # at least this much of the next tile shows
GAP = 40            # between two pictures
FOCUS_ZOOM = 1.05   # the focused tile grows this much
FRAME = 8           # the focus frame's reach outside the picture
ROW0_TITLE = 444    # below the focused video's description
TITLE_TO_ROW = 60   # from a row's title to its tiles: room for the focused tile to grow
ROW_GAP = 40        # from a row's last line to the next row's title
# A skin can name a font youtube_<role> (e.g. youtube_hero_title, with a CJK-capable file) to be used as is.
EXPLICIT_PREFIX = 'youtube_'
# Fonts made for one purpose (clocks, weather, flags, monospace) or a style that would look out of place.
UNSUITABLE = re.compile(r'mono|clock|weather|flag|italic|thin|light|symbol|icon', re.I)


def explicit_font(role, fonts):
    """The skin's own font for a role (named youtube_<role>), or None."""
    wanted = EXPLICIT_PREFIX + role
    return next((f[0] for f in fonts if f[0].lower() == wanted), None)


def pick_fonts(fonts, roles=None):
    """For each role, a font the skin names for it, else the closest one. `fonts` is
    [(name, size at 1080 lines, bold, caps)]."""
    roles = roles or ROLES
    usable = [f for f in fonts if not f[0].lower().startswith(EXPLICIT_PREFIX) and not f[3]
              and not UNSUITABLE.search(f[0])]
    picked = {}
    for role, (size, bold) in roles.items():
        named = explicit_font(role, fonts)
        if named:
            picked[role] = named
            continue
        if not usable:
            picked[role] = FALLBACK
            continue
        # A wrong weight counts like being 6 pixels off; ties go to the plainer (shorter) name.
        best = min(usable, key=lambda f: (abs(f[1] - size) + (6 if f[2] != bold else 0), len(f[0])))
        picked[role] = best[0]
    return picked


def read_fonts(font_xml, fontset_id, height):
    """[(name, size at 1080 lines, bold, caps)] from a skin's Font.xml, for the named fontset (or the first)."""
    root = ET.parse(font_xml).getroot()
    sets = root.findall('fontset')
    chosen = next((s for s in sets if s.get('id') == fontset_id), sets[0] if sets else None)
    if chosen is None:
        return []
    scale = 1080.0 / (height or 1080)
    fonts = []
    for font in chosen.findall('font'):
        name = font.findtext('name') or ''
        try:
            size = float(font.findtext('size') or 0) * scale
        except ValueError:
            continue
        style = (font.findtext('style') or '').lower()
        filename = (font.findtext('filename') or '').lower()
        bold = 'bold' in style or 'bold' in filename or name.lower().endswith('bold')
        caps = 'uppercase' in style
        if UNSUITABLE.search(filename) and not name.lower().startswith(EXPLICIT_PREFIX):
            continue
        fonts.append((name, size, bold, caps))
    return fonts


def _skin_font_xml():
    """The current skin's Font.xml and the height its layouts are made for."""
    skin_path = xbmcvfs.translatePath('special://skin/')
    root = ET.parse(os.path.join(skin_path, 'addon.xml')).getroot()
    for res in resolutions(root):
        path = os.path.join(skin_path, res.get('folder', ''), 'Font.xml')
        if os.path.exists(path):
            return path, int(res.get('height') or 1080)
    return None, 1080


def resolutions(root):
    """A skin addon.xml's resolutions, the one it marks default first. That is the one a 16:9 screen gets; the
    first listed can be another (Estuary lists 4:3 at 1440 lines first, which made every font look 3/4 its size)."""
    return sorted(root.iter('res'), key=lambda res: res.get('default') != 'true')


def _fontset():
    reply = json.loads(xbmc.executeJSONRPC(json.dumps({
        'jsonrpc': '2.0', 'id': 1, 'method': 'Settings.GetSettingValue', 'params': {'setting': 'lookandfeel.font'}})))
    return reply.get('result', {}).get('value', 'Default')


def current_fonts(roles=None):
    """The current skin's font for each of `roles` (the TV window's unless given), as pick_fonts chooses them."""
    roles = roles or ROLES
    try:
        path, height = _skin_font_xml()
        if path:
            return pick_fonts(read_fonts(path, _fontset(), height), roles)
    except (OSError, ET.ParseError, ValueError) as exc:
        kodi.log('reading the skin fonts failed: %s' % exc)
    return dict.fromkeys(roles, FALLBACK)


def geometry(columns=DEFAULT_COLUMNS):
    """The measures (@g:<name>@ in the template) for rows of `columns` tiles at 16:9."""
    if columns not in COLUMNS:
        columns = DEFAULT_COLUMNS
    width = ((ROW_RIGHT - ROW_LEFT - PAD - PEEK) // columns - GAP) // 16 * 16
    height = width * 9 // 16
    top = FRAME + int(FRAME * FOCUS_ZOOM)  # room above the picture for the frame of a grown tile
    centre_y = top + height / 2.0
    grown_bottom = int(centre_y + (height / 2.0 + FRAME) * FOCUS_ZOOM + 0.5)
    title = top + height + 16
    title_focused = max(title, grown_bottom + 8)
    slot_h = title_focused + 40 + 32 + 4
    icon = int(height * 0.43)
    g = {
        'w': width, 'h': height, 'pad': PAD, 'top': top,
        'slot_w': width + GAP, 'slot_h': slot_h,
        'title': title, 'title_focused': title_focused,
        'meta': title + 40, 'meta_focused': title_focused + 40,
        'zoom_x': PAD + width // 2, 'zoom_y': int(centre_y),
        'frame_left': PAD - FRAME, 'frame_top': top - FRAME,
        'frame_w': width + 2 * FRAME, 'frame_h': height + 2 * FRAME,
        'round_left': PAD + (width - height) // 2,
        'rframe_left': PAD + (width - height) // 2 - FRAME,
        'icon': icon, 'icon_left': PAD + (width - icon) // 2, 'icon_top': top + (height - icon) // 2,
        'text_left': PAD + 24, 'text_w': width - 48,
        'cpic_left': PAD + 20, 'cpic_top': top + 20,
        'ctext_left': PAD + 92, 'ctext_top': top + 16, 'ctext_w': width - 112, 'ctext_h': height - 29,
        'cfade_top': top + height - 83,
        'prog_left': PAD + 12, 'prog_top': top + height - 10, 'prog_w': width - 24,
        'badge_left': PAD + width - 130, 'badge_top': top + height - 45,
        'row0_title': ROW0_TITLE, 'row0_list': ROW0_TITLE + TITLE_TO_ROW,
    }
    g['row1_title'] = g['row0_list'] + slot_h + ROW_GAP
    g['row1_list'] = g['row1_title'] + TITLE_TO_ROW
    return g


def columns_setting():
    return kodi.setting_int('tv_columns') or DEFAULT_COLUMNS


def skin_colors():
    """The names of the colours the current skin defines (its colors/defaults.xml), lowercase -> as written."""
    path = os.path.join(xbmcvfs.translatePath('special://skin/'), 'colors', 'defaults.xml')
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        kodi.log('reading the skin colours failed: %s' % exc)
        return {}
    return {name.lower(): name for name in (c.get('name') for c in root.iter('color')) if name}


def color_for(role, default, colors):
    """A role's colour (@color:<role>:<AARRGGBB>@ in a template): the skin's colour named youtube_<role>, which Kodi
    looks up itself (so a skin's colour theme applies), else the template's own."""
    return colors.get(EXPLICIT_PREFIX + role, default)


def render(template, fonts, media, icon, measures=None, colors=None):
    """The template with its includes pasted in and its fonts, colours, measures, media folder and icon filled
    in. `colors` is skin_colors()'s answer."""
    measures = measures or geometry()
    colors = colors or {}
    includes = {}

    def keep_include(match):
        includes[match.group(1)] = match.group(2)
        return ''

    xml = re.sub(r'\s*<include name="(\w+)">(.*?)</include>', keep_include, template, flags=re.S)
    xml = re.sub(r'@include:(\w+)@', lambda m: includes[m.group(1)], xml)
    xml = re.sub(r'@font:(\w+)@', lambda m: fonts.get(m.group(1), FALLBACK), xml)
    xml = re.sub(r'@color:(\w+):([0-9A-Fa-f]{8})@', lambda m: color_for(m.group(1), m.group(2), colors), xml)
    xml = re.sub(r'@g:(\w+)@', lambda m: str(measures[m.group(1)]), xml)
    return xml.replace('@media@', media.replace('\\', '/')).replace('@icon@', icon.replace('\\', '/'))


def prepare(columns=None):
    """Write the window for the current skin and tile count; returns the folder to open it from."""
    fonts = current_fonts()
    kodi.log('TV interface fonts for %s: %s' % (xbmc.getSkinDir(), fonts))
    return write_window(TEMPLATE, XML_NAME, WINDOW_DIR, fonts, geometry(columns or columns_setting()))


def write_window(template_path, xml_name, folder, fonts, measures=None):
    """Write a window template made for the current skin (see render) where Kodi opens it from `folder`; returns
    `folder`. A skin's own file of that name still comes first: Kodi looks in the skin before the add-on."""
    with open(template_path, encoding='utf-8') as handle:
        template = handle.read()
    target = os.path.join(folder, 'resources', 'skins', 'Default', '1080i')
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, xml_name), 'w', encoding='utf-8') as handle:
        handle.write(render(template, fonts, MEDIA, os.path.join(MEDIA, 'icon.png'), measures, skin_colors()))
    return folder
