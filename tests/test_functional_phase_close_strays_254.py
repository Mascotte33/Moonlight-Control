import pytest
from test_phase_close import item, member, run


def stray(number, created, **extra):
    return member(number, created, state="open", phase=None, **extra)


def test_stray_issue_without_created_at_does_not_hide_the_other_rows(tmp_path):
    broken = stray(11, "2026-12-13T00:00:00Z")
    del broken["created_at"]
    assert len(run(tmp_path, [item(10), broken])) == 1


def test_stray_issue_without_state_does_not_hide_the_other_rows(tmp_path):
    broken = stray(11, "2026-12-13T00:00:00Z")
    del broken["state"]
    assert len(run(tmp_path, [item(10), broken])) == 1


def test_mixed_batch_one_old_stray_and_one_new_stray_still_blocks(tmp_path):
    old = stray(11, "2026-12-10T00:00:00Z")
    new = stray(12, "2026-12-13T00:00:00Z")
    assert run(tmp_path, [item(10), old, new]) == []


def test_mixed_batch_only_old_strays_and_closed_ones_do_not_block(tmp_path):
    old = stray(11, "2026-12-10T00:00:00Z")
    closed = member(12, "2026-12-13T00:00:00Z", state="closed", phase=None)
    assert len(run(tmp_path, [item(10), old, closed])) == 1


@pytest.mark.parametrize("created", ["2026-12-11T00:00:00Z", "2026-12-12T08:00:00Z"])
def test_stray_closed_later_lets_next_run_proceed(tmp_path, created):
    assert len(run(tmp_path, [item(10), {**stray(11, created), "state": "closed"}])) == 1
