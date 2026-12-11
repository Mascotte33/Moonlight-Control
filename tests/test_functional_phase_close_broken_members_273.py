import pytest
from test_phase_close import item, run


def without(key, **kwargs):
    broken = item(**kwargs)
    del broken[key]
    return broken


@pytest.mark.parametrize("key", ["state", "number"])
def test_broken_member_in_one_phase_does_not_stop_a_finished_phase(tmp_path, capfd, key):
    broken = without(key, number=11, phase=5, title="broken")
    [issue] = run(tmp_path, [broken, item(10, phase=5), item(20, phase=6)])
    assert issue["--title"] == "Phase 6 close-out"
    assert "Skipped milestone member without state or number" in capfd.readouterr().err


@pytest.mark.parametrize("key", ["state", "number"])
def test_null_valued_key_counts_as_not_done(tmp_path, capfd, key):
    broken = item(11, title="nulled")
    broken[key] = None
    assert run(tmp_path, [item(10), broken]) == []
    assert "Skipped milestone member without state or number" in capfd.readouterr().err


def test_broken_pull_request_member_counts_as_not_done(tmp_path):
    broken = without("state", number=41, pr=True, phase=5)
    assert run(tmp_path, [item(10), broken]) == []


def test_complete_phase_without_broken_members_is_still_closed_out(tmp_path, capfd):
    [issue] = run(tmp_path, [item(10), item(11)])
    assert issue["--title"] == "Phase 5 close-out"
    assert "Skipped milestone member" not in capfd.readouterr().err
