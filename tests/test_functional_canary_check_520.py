from __future__ import annotations

import yaml
from test_canary_check import WORKER, Canary, go

from mlc.observability.canary_check import RECENT_S
from mlc.observability.repo_files import STACK

UNITS = {"s": 1, "m": 60}


def seconds(value: str) -> int:
    return int(value[:-1]) * UNITS[value[-1]]


def test_recent_window_outlasts_the_configured_group_interval_and_one_evaluation():
    route = yaml.safe_load((STACK / "alertmanager.yml").read_text())["route"]
    prometheus = yaml.safe_load((STACK / "prometheus.yml").read_text())["global"]
    held_s = seconds(route["group_interval"]) + seconds(prometheus["evaluation_interval"])
    assert RECENT_S >= held_s


class CanaryWithHistory(Canary):
    def __init__(self) -> None:
        super().__init__()
        self.now = 0.0
        self.last_firing: float | None = None

    def host_alerts(self, host: str, state: str) -> set[str]:
        firing = super().host_alerts(host, state)
        if firing:
            self.last_firing = self.now
        return firing

    def recent_alerts(self, host: str, window_s: float) -> set[str]:
        assert host == WORKER
        recent = self.last_firing is not None and self.now - self.last_firing <= window_s
        return {"MlcBotStale"} if recent else set()


def test_quick_rerun_after_a_failed_send_waits_out_the_window(tmp_path):
    canary = CanaryWithHistory()
    canary.fail_sends = True
    for name in ("first", "second", "third"):
        (tmp_path / name).mkdir()

    code, report = go(canary, tmp_path / "first", skip_fault_sim=True)
    assert code == 1
    assert any("failed 1 phone send" in line for line in report.lines), report.lines
    assert canary.running

    canary.fail_sends = False
    canary.calls.clear()
    canary.now = 60.0
    code, report = go(canary, tmp_path / "second", skip_fault_sim=True)
    assert code == 1
    assert any(f"MlcBotStale fired for {WORKER}" in line for line in report.lines), report.lines
    assert not any(c.startswith(("stop", "start")) for c in canary.calls)

    canary.now = RECENT_S + 1
    code, report = go(canary, tmp_path / "third", skip_fault_sim=True)
    assert code == 0, report.lines
