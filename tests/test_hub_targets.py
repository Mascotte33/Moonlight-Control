import json
from pathlib import Path

import pytest

from mlc.hub.targets import DEFAULT_TARGETS, TargetsError, Worker, load_workers

REPO = Path(__file__).resolve().parents[1]


def targets(tmp_path, groups):
    path = tmp_path / "agents.json"
    path.write_text(json.dumps(groups))
    return path


def test_reads_the_prometheus_targets_file():
    assert DEFAULT_TARGETS == REPO / "infra/observability/targets/agents.json"
    assert load_workers(DEFAULT_TARGETS) == [Worker("worker-example", "http://100.64.0.10:8787")]


def test_one_worker_per_group(tmp_path):
    path = targets(
        tmp_path,
        [
            {"targets": ["127.0.0.1:1"], "labels": {"worker": "a"}},
            {"targets": ["127.0.0.1:2"], "labels": {"worker": "b"}},
        ],
    )
    assert [w.name for w in load_workers(path)] == ["a", "b"]


@pytest.mark.parametrize(
    "bad",
    [
        "not a group",
        {"targets": ["127.0.0.1:1"]},
        {"labels": {"worker": "x"}},
        {"targets": "127.0.0.1:1", "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1"], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1:99999"], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1:1/x"], "labels": {"worker": "x"}},
        {"targets": [7], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1:1"], "labels": {"worker": ""}},
        {"targets": ["127.0.0.1:1"], "labels": {"worker": "\ud800"}},
        {"targets": ["8.8.8.8:80"], "labels": {"worker": "x"}},
        {"targets": ["192.168.1.5:8787"], "labels": {"worker": "x"}},
        {"targets": ["example.com:80"], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1@example.com:80"], "labels": {"worker": "x"}},
        {"targets": ["user@127.0.0.1:80"], "labels": {"worker": "x"}},
        {"targets": ["example.com#:80"], "labels": {"worker": "x"}},
        {"targets": ["example.com?127.0.0.1:80"], "labels": {"worker": "x"}},
        {"targets": [" 127.0.0.1:80"], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1:"], "labels": {"worker": "x"}},
        {"targets": [":80"], "labels": {"worker": "x"}},
        {"targets": ["127.0.0.1:1"], "labels": "x"},
    ],
)
def test_a_bad_group_does_not_hide_the_last_good_one(tmp_path, bad, caplog):
    good = {"targets": ["127.0.0.1:2"], "labels": {"worker": "last"}}
    path = targets(tmp_path, [bad, good])
    assert load_workers(path) == [Worker("last", "http://127.0.0.1:2")]
    assert "group 0 skipped" in caplog.text


def test_duplicate_names_keep_the_first(tmp_path, caplog):
    path = targets(
        tmp_path,
        [
            {"targets": ["127.0.0.1:1"], "labels": {"worker": "a"}},
            {"targets": ["127.0.0.1:2"], "labels": {"worker": "a"}},
        ],
    )
    assert load_workers(path) == [Worker("a", "http://127.0.0.1:1")]
    assert "duplicate worker a" in caplog.text


def test_group_with_several_targets_names_each(tmp_path):
    path = targets(
        tmp_path, [{"targets": ["127.0.0.1:1", "127.0.0.1:2"], "labels": {"worker": "a"}}]
    )
    assert [w.name for w in load_workers(path)] == ["a@127.0.0.1:1", "a@127.0.0.1:2"]


@pytest.mark.parametrize(("content", "match"), [("{", "not JSON"), ("{}", "must be a list")])
def test_broken_file_is_refused(tmp_path, content, match):
    path = tmp_path / "agents.json"
    path.write_text(content)
    with pytest.raises(TargetsError, match=match):
        load_workers(path)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(TargetsError, match="not readable"):
        load_workers(tmp_path / "missing.json")
