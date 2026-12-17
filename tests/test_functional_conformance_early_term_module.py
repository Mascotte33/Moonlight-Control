import subprocess
import sys

import pytest

from mlc.conformance import cli, early_term, entry


def fresh(probe: str) -> str:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", probe], capture_output=True, text=True, timeout=30, check=True
    ).stdout.strip()


def test_entry_and_cli_share_one_recorder():
    assert entry._record is early_term._record
    assert cli.terminated_early is early_term.terminated_early


def test_cli_does_not_import_entry():
    probe = "import sys, mlc.conformance.cli; print('mlc.conformance.entry' in sys.modules)"
    assert fresh(probe) == "False"


def test_early_term_loads_nothing_heavy():
    probe = (
        "import sys; before = set(sys.modules); import mlc.conformance.early_term;"
        " print(sorted(m for m in set(sys.modules) - before"
        " if m.startswith(('zmq', 'jsonschema', 'mlc.conformance.'))"
        " and m != 'mlc.conformance.early_term'))"
    )
    assert fresh(probe) == "[]"


@pytest.mark.parametrize(
    "order",
    ["mlc.conformance.cli, mlc.conformance.entry", "mlc.conformance.entry, mlc.conformance.cli"],
)
def test_import_order_does_not_matter(order):
    assert fresh(f"import {order}; print('ok')") == "ok"


def test_signal_recorded_through_entry_handler_is_seen_by_cli():
    early_term._received.clear()
    try:
        entry._record(15, None)
        assert cli.terminated_early()
    finally:
        early_term._received.clear()
