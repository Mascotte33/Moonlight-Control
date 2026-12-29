from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from mlc.hil.sigterm import TerminatedError, sigterm_raises
from mlc.observability.alert_stack import AlertStack
from mlc.observability.errors import FaultSimError, RefusedError
from mlc.observability.fake_push import FakePush
from mlc.observability.fake_stack import FakeStack
from mlc.observability.fault_cycle import run_fault
from mlc.observability.faults import FAULTS, Fault
from mlc.observability.hub_process import HubProcess
from mlc.observability.live_mode_guard import refuse_live_bot, refuse_live_env
from mlc.observability.ports import free_ports
from mlc.observability.prometheus_api import PrometheusApi
from mlc.observability.repo_files import STACK, require_checkout
from mlc.observability.rule_windows import rule_windows
from mlc.observability.teardown import run_all, signals_ignored

LOGS = ("arduino.log", "bot.log", "agent.log", "firmware.log", "hub.log")


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mlc-fault-sim",
        description="Prove that alerts fire and resolve on simulated faults, on the fake stack.",
    )
    p.add_argument("--fault", action="append", choices=[f.name for f in FAULTS], default=None)
    p.add_argument("--out", type=Path, default=None, help="folder for the report and the logs")
    return p.parse_args(argv)


def save_logs(out: Path | None, work: Path, alerts: AlertStack) -> None:
    if out is None:
        return
    for name in LOGS:
        if (work / name).exists():
            shutil.copy(work / name, out / name)
    if (work / "compose.override.yml").exists():
        (out / "compose.log").write_text(alerts.logs())


def simulate(faults: list[Fault], out: Path | None, results: list[dict]) -> None:
    windows = rule_windows(STACK / "rules" / "mlc.yml")
    work = Path(tempfile.mkdtemp(prefix="mlc-fs-", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    agent, prometheus_port, alertmanager_port, hub_port = free_ports(4)
    push = FakePush()
    stack = FakeStack(work, agent)
    hub = HubProcess(work, hub_port, agent=(agent, stack.token), push_origin=push.origin)
    alerts = AlertStack(
        work,
        agent=(agent, stack.token),
        prometheus_port=prometheus_port,
        alertmanager_port=alertmanager_port,
        hub_port=hub_port,
    )
    problems: list[str] = []
    try:
        push.start()
        stack.start()
        refuse_live_bot(stack.state())
        hub.start(push.subscription())
        alerts.start()
        for fault in faults:
            result = run_fault(
                fault, windows[fault.alert], stack, PrometheusApi(prometheus_port), push
            )
            results.append(result)
            print(
                f"PASS {fault.name}: {fault.alert} fired after {result['fired_after_s']} s, "
                f"resolved after {result['resolved_after_s']} s",
                flush=True,
            )
    finally:
        with signals_ignored():
            problems = run_all(
                [
                    stack.stop,
                    lambda: save_logs(out, work, alerts),
                    alerts.stop,
                    hub.stop,
                    push.stop,
                    lambda: shutil.rmtree(work),
                ]
            )
            for problem in problems:
                print(f"FAIL teardown: {problem}", file=sys.stderr)
    if problems:
        raise FaultSimError("teardown failed")


def run(args: argparse.Namespace, results: list[dict]) -> int:
    try:
        refuse_live_env(os.environ)
        require_checkout()
        chosen = [f for f in FAULTS if args.fault is None or f.name in args.fault]
        with sigterm_raises():
            simulate(chosen, args.out, results)
    except RefusedError as exc:
        print(f"mlc-fault-sim: refused: {exc}", file=sys.stderr)
        return 2
    except FaultSimError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - an unexpected error must still end in a report
        print(f"FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except TerminatedError:
        return 143
    except KeyboardInterrupt:
        return 130
    return 0


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    code = run(args, results)
    if args.out:
        report = {"exit": code, "faults": results}
        (args.out / "fault-sim.json").write_text(json.dumps(report, indent=2))
    sys.exit(code)


if __name__ == "__main__":  # pragma: no cover
    main()
