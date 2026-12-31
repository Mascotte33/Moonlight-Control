import ast
from pathlib import Path

import own_port
import pytest
import test_functional_own_port_cleanup_508 as cleanup

ON_WINDOWS = {"SIGINT", "SIGTERM", "SIGBREAK", "default_int_handler", "raise_signal", "signal"}


def test_the_cleanup_file_uses_no_signal_name_that_windows_lacks():
    tree = ast.parse(Path(cleanup.__file__).read_text())
    used = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "signal"
    }
    assert used
    assert used - ON_WINDOWS == set()
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "signal"]


def leave_running(launch, log):
    port = own_port.free_port()
    proc = launch(port)
    own_port.listens(proc.pid, port)


def leave_every_attempt_running(launch, log):
    for _ in range(own_port.ATTEMPTS):
        launch(own_port.free_port())
    raise AssertionError("no own port")


@pytest.mark.parametrize(
    "case, extra, leak, reason",
    [
        (
            cleanup.test_the_missing_proc_table_of_windows_stops_the_started_server,
            (),
            leave_running,
            r"\[False\] == \[True\]",
        ),
        (
            cleanup.test_a_real_interrupt_during_the_check_stops_the_started_server,
            (),
            leave_running,
            r"\[False\] == \[True\]",
        ),
        (
            cleanup.test_a_pytest_outcome_in_the_check_stops_the_started_server,
            (pytest.fail,),
            leave_running,
            r"\[False\] == \[True\]",
        ),
        (
            cleanup.test_a_pytest_outcome_in_the_check_stops_the_started_server,
            (pytest.skip,),
            leave_running,
            r"\[False\] == \[True\]",
        ),
        (
            cleanup.test_every_retried_server_is_stopped_before_the_next_one_starts,
            (),
            leave_every_attempt_running,
            r"\[\[\], \[<Popen",
        ),
    ],
)
def test_the_cleanup_cases_still_catch_a_server_left_running(
    tmp_path, monkeypatch, case, extra, leak, reason
):
    monkeypatch.setattr(own_port, "start_on_own_port", leak)
    with pytest.raises(AssertionError, match=reason):
        case(tmp_path, monkeypatch, *extra)
