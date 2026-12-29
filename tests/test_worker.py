import re

from mlc.hub.phone_route import PHONE_DIR

HTML = (PHONE_DIR / "worker.html").read_text()


def test_the_guard_runs_right_after_the_estop_script():
    scripts = re.findall(r'<script src="([^"]+)"', HTML)
    assert scripts[scripts.index("shared/estop.js") + 1] == "estop_guard.js"


def test_the_first_warning_keeps_the_page_open_and_asks_to_reload_only_if_it_stays():
    warning = re.search(r'<p id="estop-unsent"[^>]*>([^<]+)</p>', HTML)[1]
    assert warning.startswith("E-STOP FAILED: not sent yet")
    keep_open, _, if_it_stays = warning.partition("If this message stays for 10 seconds, ")
    assert "Keep this page open" in keep_open
    assert "eload the page" not in keep_open
    assert if_it_stays == "reload the page and tap again"
