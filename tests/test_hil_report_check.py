import json

import pytest

from mlc.hil.report_check import main, report_problems

VALID = {"ok": False, "released": False, "checks": [{"check": "x", "ok": False}], "firmware": []}
NO_RELEASED = {k: v for k, v in VALID.items() if k != "released"}


@pytest.mark.parametrize(
    "content",
    [
        "{}",
        "[]",
        "null",
        "not json",
        json.dumps({**VALID, "checks": []}),
        json.dumps(NO_RELEASED),
        json.dumps({**VALID, "ok": "yes"}),
    ],
)
def test_malformed_or_empty_report_is_rejected(tmp_path, content):
    path = tmp_path / "hil-smoke.json"
    path.write_text(content)
    assert report_problems(path)
    with pytest.raises(SystemExit) as exc:
        main([str(path)])
    assert exc.value.code == 1


def test_missing_report_is_rejected(tmp_path):
    assert report_problems(tmp_path / "nope.json")


def test_failing_but_complete_report_is_accepted(tmp_path):
    path = tmp_path / "hil-smoke.json"
    path.write_text(json.dumps(VALID))
    with pytest.raises(SystemExit) as exc:
        main([str(path)])
    assert exc.value.code == 0
