import pytest
from playwright.sync_api import sync_playwright
from test_panel_board import AGENTS

ORIGIN = "http://panel.test"


def phase(number, status, tasks):
    return {
        "number": number,
        "name": f"Phase {number}",
        "status": status,
        "tasks": [
            {
                "number": 400 + n,
                "title": f"t{n}",
                "url": f"https://x/issues/{400 + n}",
                "done": n % 3 == 0,
                "state": ("done", "in progress", "not started")[n % 3],
            }
            for n in range(tasks)
        ],
    }


SNAPSHOT = {
    "updated_at": "2026-12-30T10:00:00Z",
    "phases": [phase(1, "done", 0), phase(6, "done", 6), phase(7, "current", 55)],
}


@pytest.mark.parametrize("width", [375, 768, 1110, 1600])
def test_many_tasks_wrap_inside_the_window(width):
    html = (AGENTS / "panel.html").read_text(encoding="utf-8")

    def serve(route):
        url = route.request.url
        if url.startswith(f"{ORIGIN}/status.json"):
            route.fulfill(json=SNAPSHOT)
        elif url.startswith(f"{ORIGIN}/panel.html"):
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        else:
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.route("**/*", serve)
        page.goto(f"{ORIGIN}/panel.html")
        page.locator(".rm-task").first.wait_for()
        seen = page.evaluate(
            """() => {
                const tracks = [...document.querySelectorAll(".rm-track")];
                const boxes = [...tracks[2].querySelectorAll(".rm-task")]
                    .map(t => t.getBoundingClientRect());
                return {
                    page: document.documentElement.scrollWidth,
                    right: Math.max(...tracks.map(t => t.getBoundingClientRect().right)),
                    tasks: boxes.length,
                    outside: boxes.filter(b => b.left < 0 || b.right > innerWidth).length,
                    rows: new Set(boxes.map(b => Math.round(b.top))).size,
                    lines: [...tracks[2].querySelectorAll(".rm-task")]
                        .filter(t => getComputedStyle(t, "::before").height === "3px").length,
                };
            }"""
        )
        browser.close()

    assert seen["page"] <= width
    assert seen["right"] <= width
    assert (seen["tasks"], seen["outside"], seen["lines"]) == (55, 0, 55)
    assert seen["rows"] > 1
