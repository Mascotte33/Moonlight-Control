from __future__ import annotations

from mlc.observability.fake_stack import FakeStack
from mlc.observability.fake_telegram import FakeTelegram
from mlc.observability.faults import Fault
from mlc.observability.live_mode_guard import refuse_live_bot
from mlc.observability.prometheus_api import PrometheusApi
from mlc.observability.waiting import wait_until

MARGIN_S = 60
TELEGRAM_S = 30
RELEASE_S = 5


def run_fault(
    fault: Fault,
    window_s: int,
    stack: FakeStack,
    prometheus: PrometheusApi,
    telegram: FakeTelegram,
) -> dict:
    alert = fault.alert
    wait_until(
        f"{alert}: the stack was not healthy before the fault",
        lambda: stack.running() and prometheus.agent_up() and not prometheus.alerts(),
        MARGIN_S,
    )
    state = stack.state()
    refuse_live_bot(state)
    seen = len(telegram.messages)
    released = stack.releases()
    fault.inject(stack)
    if fault.releases:
        wait_until(
            f"{alert}: {fault.name} did not release all inputs (X)",
            lambda: stack.releases() > released,
            RELEASE_S,
        )
    fired_s = wait_until(
        f"{alert} did not fire",
        lambda: alert in prometheus.alerts("firing"),
        window_s + MARGIN_S,
    )
    wait_until(
        f"{alert}: no FIRING Telegram message",
        lambda: telegram.lines("FIRING", alert, seen),
        TELEGRAM_S,
    )
    others = prometheus.alerts("firing") - {alert}
    fault.clear(stack)
    resolved_s = wait_until(
        f"{alert} did not resolve", lambda: alert not in prometheus.alerts(), MARGIN_S
    )
    wait_until(
        f"{alert}: no RESOLVED Telegram message",
        lambda: telegram.lines("RESOLVED", alert, seen),
        TELEGRAM_S,
    )
    return {
        "fault": fault.name,
        "alert": alert,
        "live_mode": state["snapshot"]["bot"]["live_mode"],
        "for_s": window_s,
        "fired_after_s": fired_s,
        "resolved_after_s": resolved_s,
        "releases": stack.releases() - released,
        "other_alerts_firing": sorted(others),
        "telegram": telegram.messages[seen:],
    }
