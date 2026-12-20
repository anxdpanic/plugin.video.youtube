"""What a skin's own youtube-tv.xml or youtube-overlay.xml can rely on (docs/skinning.md): the control ids the code
looks up and the properties it sets. A change to one of these breaks skins' layouts without an error, so it fails
here until this list, the bundled templates and docs/skinning.md are changed with it."""
import os
import re

import pytest

from resources.lib.youtube import overlay, seekpreview
from resources.lib.youtube.tv import window

ROOT = os.path.join(os.path.dirname(__file__), '..')
SOURCES = os.path.join(ROOT, 'plugin.video.youtube', 'resources', 'lib', 'youtube')
TEMPLATES = os.path.join(ROOT, 'plugin.video.youtube', 'resources', 'tv')
DOCS = os.path.join(ROOT, 'docs', 'skinning.md')

CONTROLS = {
    'youtube-tv.xml': {100: window.RAIL, 200: window.ROWS[0], 201: window.ROWS[1]},
    'youtube-overlay.xml': {50: overlay.LIST, 51: overlay.CHAT_LIST, 101: overlay.TAB_BUTTONS[overlay.COMMENTS],
                            102: overlay.TAB_BUTTONS[overlay.RELATED], 103: overlay.ORDER_BUTTON,
                            104: overlay.TAB_BUTTONS[overlay.CHAT]},
}
# Properties set on the window (Window.Property) and on its items (ListItem.Property).
WINDOW_PROPERTIES = {
    'youtube-tv.xml': {'screen.title', 'row0.title', 'row1.title', 'message', 'busy', 'plot.scroll'},
    'youtube-overlay.xml': {'tab', 'heading', 'busy', 'empty', 'has_chat', 'can_order', 'order'},
}
ITEM_PROPERTIES = {
    'youtube-tv.xml': {'plot', 'badge', 'badge_color', 'progress', 'round', 'icon_tile', 'text_tile', 'comment_tile',
                       'text', 'current', 'wave', 'tint'},
    'youtube-overlay.xml': {'kind', 'text'},
}
# Set for skins and the code's own use, but not drawn by the bundled layouts: a video's facts among them.
UNDRAWN = {'author', 'video_id'} | set(overlay.FACTS)
HOME_PROPERTIES = {overlay.VIDEO_PROPERTY, overlay.LIVE_PROPERTY, overlay.LIKE_PROPERTY,
                   seekpreview.SHEET, seekpreview.GRID, seekpreview.COL, seekpreview.ROW, seekpreview.AT}
COLOR_ROLES = {'background', 'surface', 'accent', 'text', 'text_dim'}


def read(path):
    with open(path, encoding='utf-8') as handle:
        return handle.read()


def code():
    """Every source file of the add-on, as one text."""
    return '\n'.join(read(os.path.join(folder, name)) for folder, _, names in os.walk(SOURCES)
                     for name in names if name.endswith('.py'))


def set_by_code():
    """The property names the code sets: setProperty('name', ...), setProperty(<NAME>_PROPERTY, ...) of
    overlay's, setProperty(<NAME>, ...) of seekpreview's, and the TV window's two it builds."""
    text = code()
    names = set(re.findall(r"setProperty\(\s*'([\w.]+)'", text))
    names |= {getattr(overlay, constant) for constant in re.findall(r'setProperty\((?:overlay\.)?(\w+_PROPERTY)', text)
              if hasattr(overlay, constant)}
    seek = read(os.path.join(SOURCES, 'seekpreview.py'))
    names |= {getattr(seekpreview, constant) for constant in re.findall(r'setProperty\(([A-Z_]+),', seek)}
    return names | {window.PLOT_SCROLL, 'row0.title', 'row1.title'} | facts_set()


def facts_set():
    """A video's facts, which router.fact_properties names and router.set_properties sets, when the code does."""
    text = code()
    assert 'set_properties(li, fact_properties(' in text and 'set_properties(li, facts)' in text
    return set(overlay.FACTS)


def layout(template):
    """A bundled template without its comments."""
    return re.sub(r'<!--.*?-->', '', read(os.path.join(TEMPLATES, template)), flags=re.S)


@pytest.mark.parametrize('template', sorted(CONTROLS))
def test_the_templates_keep_the_control_ids_the_code_looks_up(template):
    text = layout(template)
    for documented, used in CONTROLS[template].items():
        assert documented == used, 'the code moved control %d to %d' % (documented, used)
        assert re.search(r'<control type="\w+" id="%d"' % used, text), '%s lost control %d' % (template, used)


@pytest.mark.parametrize('template', sorted(CONTROLS))
def test_the_templates_draw_only_properties_the_code_sets(template):
    text = layout(template)
    windows = set(re.findall(r'(?<!Home\))Window\.Property\(([\w.]+)\)', text))
    items = set(re.findall(r'ListItem\.Property\(([\w.]+)\)', text))
    assert windows == WINDOW_PROPERTIES[template]
    assert items == ITEM_PROPERTIES[template]


def test_the_code_sets_every_property_in_the_contract():
    contract = set().union(*WINDOW_PROPERTIES.values(), *ITEM_PROPERTIES.values(), UNDRAWN, HOME_PROPERTIES)
    assert contract - set_by_code() == set()


def test_the_docs_list_every_control_and_property():
    docs = read(DOCS)
    contract = set().union(*WINDOW_PROPERTIES.values(), *ITEM_PROPERTIES.values(), UNDRAWN, HOME_PROPERTIES)
    ids = {used for controls in CONTROLS.values() for used in controls.values()}
    missing = {name for name in contract if '`%s`' % name not in docs}
    missing |= {str(i) for i in ids if '`%d`' % i not in docs}
    missing |= {role for role in COLOR_ROLES if '`youtube_%s`' % role not in docs}
    assert missing == set()


@pytest.mark.parametrize('template', sorted(CONTROLS))
def test_the_templates_colours_are_the_documented_roles(template):
    roles = set(re.findall(r'@color:(\w+):[0-9A-Fa-f]{8}@', layout(template)))
    assert roles and roles <= COLOR_ROLES
