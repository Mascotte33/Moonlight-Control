import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "fetch_evidence", Path(__file__).parents[1] / "scripts" / "agents" / "fetch-evidence.py"
)
fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetch)


def make_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def fake_gh(artifacts, archives, calls):
    def gh(*args):
        calls.append(args)
        if args[0] == "pr":
            return json.dumps([{"number": n} for n in (5, 6)]).encode()
        url = args[1]
        if url.endswith("/zip"):
            return archives[int(url.split("/")[-2])]
        return json.dumps({"artifacts": artifacts}).encode()

    return gh


def test_extract_keeps_only_json_and_png_two_levels_deep(tmp_path):
    archive = make_zip(
        {
            "run-1/health-ok.json": b"{}",
            "run-1/shot.png": b"png",
            "run-1/evil.sh": b"x",
            "../escape.json": b"{}",
            "run-1/sub/deep.json": b"{}",
            "top.json": b"{}",
        }
    )
    fetch.extract(archive, tmp_path / "out")
    names = sorted(
        str(p.relative_to(tmp_path / "out")) for p in (tmp_path / "out").rglob("*") if p.is_file()
    )
    assert names == ["run-1/health-ok.json", "run-1/shot.png"]
    assert not (tmp_path / "escape.json").exists()


def artifact(id, created_at, pr=5, expired=False):
    return {
        "id": id,
        "name": f"verify-evidence-pr-{pr}",
        "created_at": created_at,
        "expired": expired,
    }


def test_newest_unexpired_artifact_is_chosen_per_pr_with_one_api_call(monkeypatch):
    calls = []
    artifacts = [
        artifact(1, "2026-01-01T00:00:00Z"),
        artifact(2, "2026-03-01T00:00:00Z", expired=True),
        artifact(3, "2026-02-01T00:00:00Z"),
        artifact(4, "2026-01-05T00:00:00Z", pr=6),
        {"id": 9, "name": "other", "created_at": "2026-04-01T00:00:00Z", "expired": False},
    ]
    monkeypatch.setattr(fetch, "gh", fake_gh(artifacts, {}, calls))
    newest = fetch.newest_artifacts()
    assert {pr: a["id"] for pr, a in newest.items()} == {5: 3, 6: 4}
    assert len(calls) == 1


def test_no_artifact_means_nothing_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "gh", fake_gh([], {}, []))
    fetch.fetch_pr(5, tmp_path, {})
    assert list(tmp_path.iterdir()) == []


def test_fetch_downloads_once_then_reuses_cache_and_replaces_on_newer(tmp_path, monkeypatch):
    calls = []
    first = artifact(10, "2026-01-01T00:00:00Z")
    archives = {10: make_zip({"r1/a.json": b"{}"}), 11: make_zip({"r2/b.json": b"{}"})}
    monkeypatch.setattr(fetch, "gh", fake_gh([], archives, calls))
    fetch.fetch_pr(5, tmp_path, {5: first})
    fetch.fetch_pr(5, tmp_path, {5: first})
    assert sum(1 for c in calls if c[1].endswith("/zip")) == 1
    assert (tmp_path / "pr-5" / "r1" / "a.json").is_file()
    meta = json.loads((tmp_path / "pr-5" / "artifact.json").read_text())
    assert meta == {"id": 10, "created_at": "2026-01-01T00:00:00Z", "pr": 5}

    fetch.fetch_pr(5, tmp_path, {5: artifact(11, "2026-02-01T00:00:00Z")})
    assert not (tmp_path / "pr-5" / "r1").exists()
    assert (tmp_path / "pr-5" / "r2" / "b.json").is_file()


def test_failed_download_does_not_block_the_next_good_one(tmp_path, monkeypatch):
    latest = artifact(10, "2026-01-01T00:00:00Z")
    archives = {10: b"not a zip"}
    monkeypatch.setattr(fetch, "gh", fake_gh([], archives, []))
    with pytest.raises(zipfile.BadZipFile):
        fetch.fetch_pr(5, tmp_path, {5: latest})
    assert not (tmp_path / ".pr-5.new").exists()

    archives[10] = make_zip({"r1/a.json": b"{}"})
    fetch.fetch_pr(5, tmp_path, {5: latest})
    assert (tmp_path / "pr-5" / "artifact.json").is_file()
    assert (tmp_path / "pr-5" / "r1" / "a.json").is_file()


def test_leftover_staging_dir_from_a_killed_run_is_cleared(tmp_path, monkeypatch):
    stale = tmp_path / ".pr-5.new"
    stale.mkdir()
    (stale / "junk.json").write_text("{}")
    monkeypatch.setattr(fetch, "gh", fake_gh([], {10: make_zip({"r1/a.json": b"{}"})}, []))
    fetch.fetch_pr(5, tmp_path, {5: artifact(10, "2026-01-01T00:00:00Z")})
    assert not (tmp_path / "pr-5" / "junk.json").exists()
    assert (tmp_path / "pr-5" / "r1" / "a.json").is_file()


def test_one_failing_pr_does_not_stop_the_others(tmp_path, monkeypatch):
    seen = []

    def fetch_pr(pr, cache, artifacts):
        seen.append(pr)
        if pr == 1:
            raise zipfile.BadZipFile("broken")

    monkeypatch.setattr(fetch, "fetch_pr", fetch_pr)
    monkeypatch.setattr(fetch, "newest_artifacts", lambda: {})
    assert fetch.main(["x", str(tmp_path / "cache"), "1", "2"]) == 0
    assert seen == [1, 2]
