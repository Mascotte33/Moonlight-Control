import pytest
from test_functional_panel_board_age_512 import render_error
from test_panel_board_functional import NODE

COLUMNS = [{"name": "Todo", "items": []}]
CUT = "board is incomplete, more pages exist"
KEPT = "gh api graphql exit code 1, showing the last good board from 2026-11-30 09:05"


@pytest.mark.skipif(NODE is None, reason="node not installed")
@pytest.mark.parametrize(
    ("columns", "error", "shown"),
    [
        (COLUMNS, CUT, f"Board shown in part: {CUT}"),
        (COLUMNS, KEPT, f"Board not refreshed: {KEPT}"),
        ([], "project not found", "Board unavailable: project not found"),
        (COLUMNS, "", ""),
    ],
    ids=["cut-short", "kept", "none", "fresh"],
)
def test_board_error_line_says_what_happened(columns, error, shown):
    assert render_error({"columns": columns, "error": error}) == shown
