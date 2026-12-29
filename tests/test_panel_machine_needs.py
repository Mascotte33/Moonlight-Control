import json
import shutil

import pytest
from playwright.sync_api import sync_playwright
from test_functional_panel_task_state_443 import ORIGIN, open_issue, snapshot_of
from test_panel_stale import AGENTS

pytestmark = pytest.mark.skipif(shutil.which("pwsh") is None, reason="pwsh not installed")


def render(snapshot):
    files = {"/panel.html": (AGENTS / "panel.html").read_text(), "/status.json": snapshot}

    def serve(route):
        body = files.get(route.request.url.removeprefix(ORIGIN).split("?")[0])
        if body is None:
            route.fulfill(status=404)
        elif isinstance(body, str):
            route.fulfill(status=200, content_type="text/html", body=body)
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route(f"{ORIGIN}/**", serve)
        page.goto(f"{ORIGIN}/panel.html")
        card = page.locator("#team .agent", has_text="Machine operator")
        card.wait_for()
        items = page.locator("#needs-list li")
        view = {
            "needs": items.all_inner_texts(),
            "links": [a.get_attribute("href") for a in items.locator("a").all()],
            "chip": card.locator(".chip").inner_text(),
            "task": card.locator(".task").inner_text(),
        }
        browser.close()
    return view


def panel_for(tmp_path, *issues):
    rows = [{**issue, "url": issue["html_url"]} for issue in issues]
    return render(snapshot_of(tmp_path, rows, [], []))


def test_machine_issues_without_needs_human_do_not_ask_for_the_owner(tmp_path):
    view = panel_for(tmp_path, open_issue(5, "machine"), open_issue(6, "machine", "blocked"))
    assert view["needs"] == []
    assert view["task"] == "2 machine issue(s) open"
    assert "Ready" in view["chip"]


def test_machine_issue_with_needs_human_is_listed_once(tmp_path):
    view = panel_for(tmp_path, open_issue(6, "machine"), open_issue(5, "machine", "needs-human"))
    assert len(view["needs"]) == 1, view["needs"]
    assert "Issue #5 t5" in view["needs"][0]
    assert view["links"] == ["https://x/issues/5"]
    assert view["task"] == "2 machine issue(s) open"
    assert "Ready" in view["chip"]


def test_no_machine_issues_says_so(tmp_path):
    view = panel_for(tmp_path, open_issue(5, "agent-ready"))
    assert view["needs"] == []
    assert view["task"] == "No machine issues open."
    assert "Ready" in view["chip"]
