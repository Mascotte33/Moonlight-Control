import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
CI = ROOT / "scripts" / "ci"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = load(CI / "metrics-backfill.py")
links = load(ROOT / "scripts" / "agents" / "pr-links.py")
rows_mod = load(ROOT / "scripts" / "agents" / "token-rows.py")

TOKENS = [
    {"role": "builder", "pr": 5, "issue": 3, "cost_usd": 1.5, "timestamp": "2026-12-01T10:00:00Z"},
    {"role": "tester", "pr": None, "issue": 3, "cost_usd": "bad"},
    "not-a-dict",
]


def test_backfill_mixed_batch_survives_bad_lines():
    good = {"pr": 5, "issue": 3, "merged_at": "2026-12-02T00:00:00Z"}
    text = "\n".join(
        [
            "garbage{",
            "[1, 2]",
            json.dumps({"title": "no pr"}),
            json.dumps({"pr": "x", "merged_at": None}),
            json.dumps(good),
        ]
    )
    out = backfill.backfill(text, [r for r in TOKENS if isinstance(r, dict)]).splitlines()
    assert out[0] == "garbage{" and out[1] == "[1, 2]"
    row = json.loads(out[-1])
    assert row["agents"]["builder"]["cost_usd"] == 1.5
    assert row["agents"]["tester"]["cost_usd"] == 0


def test_backfill_cli_without_token_file_or_metrics(tmp_path):
    path = tmp_path / "m.jsonl"
    done = subprocess.run(  # noqa: S603 fixed argv, no shell
        [sys.executable, str(CI / "metrics-backfill.py"), str(path)], capture_output=True
    )
    assert done.returncode == 0 and not path.exists()


def test_gh_missing_gives_no_links(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert links.fetch_prs("o/r") == []


@pytest.mark.parametrize("zone", ["UTC", "Europe/Warsaw"])
def test_timestamp_is_the_same_instant_in_any_zone(zone):
    code = (
        "import importlib.util,json,sys;"
        "s=importlib.util.spec_from_file_location('t',sys.argv[1]);"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        "print(m.ended_at({'ended':'2026-12-01T23:30:00+01:00','mtime':0}))"
    )
    env = {**os.environ, "TZ": zone}
    done = subprocess.run(  # noqa: S603 fixed argv, no shell
        [sys.executable, "-I", "-c", code, str(ROOT / "scripts/agents/token-rows.py")],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    assert done.stdout.strip() == "2026-12-01T22:30:00Z"


def test_ended_at_falls_back_to_mtime_on_garbage():
    assert rows_mod.ended_at({"ended": "nonsense", "mtime": 0}) == "1970-01-01T00:00:00Z"
    assert rows_mod.ended_at({"ended": None, "mtime": 0}) == "1970-01-01T00:00:00Z"
