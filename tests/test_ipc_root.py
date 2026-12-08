import re
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parent
LIMIT = 100


def test_longest_ipc_path_stays_under_the_af_unix_limit(ipc_root):
    longest = ipc_root / "verify-root" / time.strftime("%Y%m%d-%H%M%S") / "telemetry"
    assert len(bytes(longest)) <= LIMIT


def test_every_ipc_endpoint_in_tests_is_built_from_the_shared_root():
    built = re.compile(r"ipc://\{(?!(?:self\.)?ipc_root\})[^}]*\}")
    offenders = [
        f"{path.name}: {match}"
        for path in sorted(TESTS.glob("*.py"))
        for match in built.findall(path.read_text())
    ]
    assert offenders == []
