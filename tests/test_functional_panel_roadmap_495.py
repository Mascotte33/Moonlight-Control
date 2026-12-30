from itertools import pairwise

import pytest
from playwright.sync_api import sync_playwright
from test_functional_panel_roadmap_wrap import ORIGIN, phase
from test_panel_board import AGENTS

SNAPSHOT = {
    "updated_at": "2026-12-30T10:00:00Z",
    "phases": [
        phase(1, "done", 0),
        phase(2, "done", 1),
        phase(3, "done", 2),
        phase(8, "later", 0),
        {**phase(7, "current", 55), "tokens": 987_654_321, "name": "W" * 40},
    ],
}

MEASURE = """() => [...document.querySelectorAll(".rm-row")].map(row => {
    const track = row.querySelector(".rm-track");
    const t = track.getBoundingClientRect();
    const empty = track.querySelector(".rm-empty")?.getBoundingClientRect();
    const tasks = [...track.querySelectorAll(".rm-task")].map(task => {
        const box = task.querySelector(".rm-box");
        box.scrollIntoView({block: "center"});
        const b = box.getBoundingClientRect();
        const hit = document.elementFromPoint(b.left + b.width / 2, b.top + 14);
        const r = task.getBoundingClientRect();
        return {left: r.left, right: r.right, top: Math.round(r.top + scrollY),
                bottom: r.bottom + scrollY, onTop: hit === box,
                line: getComputedStyle(task, "::before").backgroundColor,
                width: parseFloat(getComputedStyle(task, "::before").width)};
    });
    return {tasks, left: t.left, right: t.right, width: t.width,
            trackLine: getComputedStyle(track, "::before").height,
            emptyOffset: empty
                ? Math.abs((empty.left + empty.right) / 2 - (t.left + t.right) / 2) : null,
            page: document.documentElement.scrollWidth};
})"""


@pytest.mark.parametrize("width", [320, 600, 601, 1110])
def test_roadmap_lines_and_rows_hold_for_every_kind_of_phase(width):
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
        rows = page.evaluate(MEASURE)
        browser.close()

    empty_done, one, two, empty_later, many = rows
    assert all(row["page"] <= width for row in rows)

    for row in (empty_done, empty_later):
        assert row["trackLine"] == "3px"
        assert row["emptyOffset"] <= 1

    for row, count in ((one, 1), (two, 2), (many, 55)):
        tasks = row["tasks"]
        assert row["trackLine"] != "3px"
        assert len(tasks) == count
        assert all(t["onTop"] for t in tasks)
        assert all(t["left"] >= row["left"] - 1 and t["right"] <= row["right"] + 1 for t in tasks)
        assert all(abs(t["width"] - (t["right"] - t["left"])) <= 1 for t in tasks)
        lines = {}
        for task in tasks:
            lines.setdefault(task["top"], []).append(task)
        for items in lines.values():
            assert all(abs(a["right"] - b["left"]) <= 1 for a, b in pairwise(items))
        tops = sorted(lines)
        for above, below in pairwise(tops):
            assert max(t["bottom"] for t in lines[above]) <= below

    for row in (one, two):
        assert abs(row["tasks"][0]["left"] - row["left"]) <= 1
        assert abs(row["tasks"][-1]["right"] - row["right"]) <= 1

    assert len({t["line"] for t in one["tasks"] + two["tasks"]}) == 1
    assert len({t["line"] for t in many["tasks"]}) == 1
    assert one["tasks"][0]["line"] != many["tasks"][0]["line"]
