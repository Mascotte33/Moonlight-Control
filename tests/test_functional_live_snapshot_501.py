import pytest
from test_functional_live_snapshot_425 import read_while_rewritten


def test_deadline_names_both_counts_when_only_the_reads_fall_short():
    with pytest.raises(AssertionError, match=r"timed out after 0 reads and 201 rewrites"):
        read_while_rewritten(lambda: "ok", [1] * 201, deadline_s=0)


def test_a_bad_answer_on_the_last_read_is_returned():
    answers = iter(["ok"] * 199 + ["invalid"])

    assert read_while_rewritten(lambda: next(answers), [1] * 201)[-1] == "invalid"


def test_a_failed_read_is_raised_and_not_retried():
    calls = []

    def read():
        calls.append(1)
        raise ConnectionError("agent gone")

    with pytest.raises(ConnectionError, match="agent gone"):
        read_while_rewritten(read, [])
    assert len(calls) == 1
