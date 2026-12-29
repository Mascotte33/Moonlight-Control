import re

from mlc.hub.phone_route import PHONE_DIR

HTML = (PHONE_DIR / "worker.html").read_text()


def test_the_guard_runs_right_after_the_estop_script():
    scripts = re.findall(r'<script src="([^"]+)"', HTML)
    assert scripts[scripts.index("shared/estop.js") + 1] == "estop_guard.js"


def test_the_first_warning_keeps_the_page_open_so_the_tap_is_still_sent():
    warning = re.search(r'<p id="estop-unsent"[^>]*>([^<]+)</p>', HTML)[1]
    assert warning.startswith("E-STOP FAILED: not sent yet")
    assert "Keep this page open" in warning
    assert "eload the page" not in warning
