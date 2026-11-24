import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "progress_snapshot", Path(__file__).parents[1] / "scripts" / "agents" / "progress-snapshot.py"
)
progress = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(progress)

FEATURE = "\n".join(
    [
        "# Agent health",
        "",
        "Text.",
        "",
        "## Sub-features",
        "",
        "- `health-ok` ok.",
        "- `health-stale` s.",
        "",
        "## How",
        "",
    ]
)


def features_dir(tmp_path, files=("agent-health",), index=()):
    root = tmp_path / "features"
    root.mkdir()
    for slug in files:
        (root / f"{slug}.md").write_text(FEATURE.replace("Agent health", slug.title()))
    links = "\n".join(f"- [x](./{slug}.md): d" for slug in index)
    (root / "README.md").write_text(f"# Map\n\n## Features\n\n{links}\n")
    return root


def pr(number, files=(), merged_at=None, comments=()):
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/o/r/pull/{number}",
        "files": [{"path": f} for f in files],
        "mergedAt": merged_at,
        "comments": [{"body": c} for c in comments],
    }


def add_evidence(cache, pr_number, created_at, run, name, content, ext="json"):
    root = cache / f"pr-{pr_number}"
    (root / run).mkdir(parents=True, exist_ok=True)
    (root / "artifact.json").write_text(
        json.dumps({"id": 1, "pr": pr_number, "created_at": created_at})
    )
    path = root / run / f"{name}.{ext}"
    path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode())


def test_empty_everything_does_not_fail(tmp_path):
    data = progress.build(tmp_path / "missing-dir", [], [], tmp_path / "no-cache")
    assert data == {"features": [], "timeline": []}


def test_feature_on_disk_without_open_pr_is_done_and_links_latest_merged(tmp_path):
    path = "verify/features/agent-health.md"
    merged = [pr(3, [path], "2026-01-01T00:00:00Z"), pr(5, [path], "2026-02-01T00:00:00Z")]
    rows = progress.build(features_dir(tmp_path), [], merged, tmp_path / "c")["features"]
    assert rows[0]["status"] == "done"
    assert rows[0]["pr"]["number"] == 5
    assert rows[0]["title"] == "Agent-Health"


def test_open_pr_touching_the_file_makes_it_in_progress(tmp_path):
    path = "verify/features/agent-health.md"
    rows = progress.build(
        features_dir(tmp_path), [pr(9, [path])], [pr(3, [path], "x")], tmp_path / "c"
    )["features"]
    assert rows[0]["status"] == "in progress"
    assert rows[0]["pr"]["number"] == 9


def test_indexed_feature_without_file_is_missing(tmp_path):
    root = features_dir(tmp_path, files=(), index=("firmware-flash",))
    rows = progress.build(root, [], [], tmp_path / "c")["features"]
    assert rows == [
        {
            "slug": "firmware-flash",
            "title": "Firmware Flash",
            "status": "missing",
            "pr": None,
            "evidence": {"items": [], "screenshots": []},
        }
    ]


def test_new_feature_file_only_in_open_pr_is_in_progress(tmp_path):
    root = features_dir(tmp_path, files=())
    rows = progress.build(
        root, [pr(4, ["verify/features/panel.md", "src/x.py"])], [], tmp_path / "c"
    )["features"]
    assert [(r["slug"], r["status"], r["pr"]["number"]) for r in rows] == [
        ("panel", "in progress", 4)
    ]


def test_newest_evidence_wins_per_sub_feature(tmp_path):
    cache = tmp_path / "cache"
    old = {"request": "GET /health", "response": {"bot": "stale"}}
    new = {"request": "GET /health", "response": {"bot": "ok"}}
    add_evidence(cache, 3, "2026-01-01T00:00:00Z", "run-a", "health-ok", old)
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "health-ok", new)
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "unrelated", new)
    row = progress.build(features_dir(tmp_path), [], [], cache)["features"][0]
    assert [i["name"] for i in row["evidence"]["items"]] == ["health-ok"]
    item = row["evidence"]["items"][0]
    assert item["pr"] == 7
    assert item["request"] == "GET /health"
    assert '"bot": "ok"' in item["response"]


def test_screenshots_become_thumbnails_for_the_matching_feature(tmp_path):
    cache = tmp_path / "cache"
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "health-ok", b"\x89PNG", ext="png")
    row = progress.build(features_dir(tmp_path), [], [], cache)["features"][0]
    assert row["evidence"]["items"] == []
    assert row["evidence"]["screenshots"] == [
        {"name": "health-ok", "url": "evidence/pr-7/run-b/health-ok.png", "pr": 7}
    ]


def test_screenshot_and_json_with_the_same_name_both_show(tmp_path):
    cache = tmp_path / "cache"
    body = {"request": "GET /health", "response": {"bot": "ok"}}
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "health-ok", body)
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "health-ok", b"\x89PNG", ext="png")
    evidence = progress.build(features_dir(tmp_path), [], [], cache)["features"][0]["evidence"]
    assert [i["name"] for i in evidence["items"]] == ["health-ok"]
    assert [s["name"] for s in evidence["screenshots"]] == ["health-ok"]


def test_serial_transcript_and_cmd_reply_are_summarised():
    transcript = [{"sent": "P", "reply": "OK"}, {"sent": "X", "reply": "OK"}]
    assert progress.summarize_evidence(transcript) == {
        "request": "P -> OK",
        "response": "P -> OK; X -> OK",
    }
    cmd = {"request": {"cmd": "estop"}, "reply": {"ok": True}}
    assert progress.summarize_evidence(cmd) == {
        "request": '{"cmd": "estop"}',
        "response": '{"ok": true}',
    }


def test_long_summaries_are_truncated():
    out = progress.summarize_evidence({"request": "GET /x", "response": "y" * 1000})
    assert len(out["response"]) == progress.SUMMARY_LIMIT


def test_corrupt_evidence_is_ignored(tmp_path):
    cache = tmp_path / "cache"
    add_evidence(cache, 7, "2026-03-01T00:00:00Z", "run-b", "health-ok", b"{not json", ext="json")
    row = progress.build(features_dir(tmp_path), [], [], cache)["features"][0]
    assert row["evidence"] == {"items": [], "screenshots": []}


def test_timeline_is_newest_first_with_tester_verdicts(tmp_path):
    merged = [
        pr(1, merged_at="2026-01-01T00:00:00Z", comments=["FUNCTIONAL-TEST: PASS"]),
        pr(
            2,
            merged_at="2026-03-01T00:00:00Z",
            comments=["FUNCTIONAL-TEST: FAIL", "FUNCTIONAL-TEST: PASS"],
        ),
        pr(3, merged_at="2026-02-01T00:00:00Z", comments=["FUNCTIONAL-TEST: FAIL"]),
        pr(4, merged_at="2026-04-01T00:00:00Z", comments=["looks good"]),
    ]
    rows = progress.build(features_dir(tmp_path), [], merged, tmp_path / "c")["timeline"]
    assert [(r["number"], r["verdict"]) for r in rows] == [
        (4, "SKIPPED"),
        (2, "PASS"),
        (3, "FAIL"),
        (1, "PASS"),
    ]
    assert rows[0]["title"] == "PR 4"
