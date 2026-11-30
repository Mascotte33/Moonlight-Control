import re

from test_panel_board import AGENTS

HTML = (AGENTS / "panel.html").read_text()


def test_board_view_lifts_width_cap_only_while_visible():
    assert ".wrap { max-width: 1200px;" in HTML
    rule = re.search(r"\.wrap:has\(#view-board:not\(\[hidden\]\)\)\s*\{([^}]*)\}", HTML)
    assert rule is not None
    assert "max-width: none" in rule.group(1)


def test_board_tab_toggles_hidden_on_view_so_other_tabs_keep_cap():
    assert 'id="view-board"' in HTML
    assert ".hidden = t !== name" in HTML


def test_board_cards_and_titles_are_roomier():
    title = re.search(r"\.bd-title \{[^}]*font-size: (\d+)px", HTML)
    assert title and int(title.group(1)) == 15
    card = re.search(r"\.bd-card \{[^}]*padding: (\d+)px (\d+)px", HTML)
    assert card and (int(card.group(1)), int(card.group(2))) == (14, 16)
