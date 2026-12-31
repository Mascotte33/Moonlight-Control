from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from mlc.deploy.ansible_run import Ansible
from mlc.deploy.checks import failed_check, reported_live_mode
from mlc.deploy.hosts import Host, rollout_order
from mlc.hil.sigterm import TerminatedError, sigterm_raises
from mlc.observability.errors import FaultSimError, RefusedError
from mlc.observability.listeners import listener_problems
from mlc.observability.live_mode_guard import refuse_live_env
from mlc.observability.notifications import PhoneSends, read_phone_sends
from mlc.observability.prometheus_api import PrometheusApi
from mlc.observability.repo_files import REPO, STACK, require_checkout
from mlc.observability.waiting import wait_until

PROMETHEUS, ALERTMANAGER, GRAFANA = 9090, 9093, 3000
BOT_DOWN_ALERTS = {"MlcBotStale", "MlcNoBot", "MlcBotStopped"}
READY_S = 120.0
TARGET_UP_S = 90.0
FIRE_S = 180.0
GROUP_INTERVAL_S = 300.0
SEND_S = GROUP_INTERVAL_S + 120.0
RECENT_S = GROUP_INTERVAL_S + 60.0
BOT_BACK_S = 120.0
RESOLVE_S = 180.0
RESOLVED_SEND_S = 420.0


class CheckFailed(FaultSimError):
    pass


def _http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=5) as reply:  # noqa: S310 - fixed loopback URL
            return reply.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, capture_output=True, text=True, check=False)  # noqa: S603 - argv built here, no shell
    except OSError as exc:
        return subprocess.CompletedProcess(argv, 127, "", f"{argv[0]}: {exc}")


@dataclass
class Machine:
    ansible: Ansible
    token: str
    run: Callable[[list[str]], subprocess.CompletedProcess[str]] = _run
    http_ok: Callable[[str], bool] = _http_ok
    prometheus: PrometheusApi = field(default_factory=lambda: PrometheusApi(PROMETHEUS))
    sends: Callable[[], PhoneSends] = lambda: read_phone_sends(ALERTMANAGER)
    live_mode: Callable[[Host, str], bool | None] = reported_live_mode
    agent_failure: Callable[[Host, str], str | None] = failed_check
    wait: Callable[[str, Callable[[], object], float], float] = wait_until


@dataclass
class Report:
    out: Path
    lines: list[str] = field(default_factory=list)

    def add(self, status: str, step: str, detail: str) -> None:
        line = f"{status} {step}: {detail}"
        self.lines.append(line)
        print(f"mlc-canary-check: {line}", flush=True)

    def save(self, name: str, text: str) -> None:
        (self.out / name).write_text(text)


def canary_worker(targets: Path, host: Host) -> str:
    instance = f"{host.address}:{host.port}"
    try:
        groups = json.loads(targets.read_text())
    except ValueError as exc:
        raise CheckFailed(f"{targets} is not valid JSON: {exc}") from exc
    if not isinstance(groups, list):
        raise CheckFailed(f"{targets} must be a list of scrape groups")
    for group in groups:
        if not isinstance(group, dict):
            raise CheckFailed(f"{targets} has a scrape group that is not an object: {group!r}")
        if instance in (group.get("targets") or []):
            labels = group.get("labels")
            worker = labels.get("worker") if isinstance(labels, dict) else None
            if not worker:
                raise CheckFailed(f"{targets} gives the canary {instance} no worker label")
            return str(worker)
    raise CheckFailed(f"{targets} does not list the canary {host.name} at {instance}")


class CanaryCheck:
    def __init__(self, machine: Machine, host: Host, env_file: Path, report: Report) -> None:
        self.m = machine
        self.host = host
        self.env_file = env_file
        self.report = report
        self.bot_stopped = False

    def _compose(self, *args: str) -> subprocess.CompletedProcess[str]:
        files = ("--env-file", str(self.env_file), "-f", str(STACK / "compose.yml"))
        return self.m.run(["docker", "compose", *files, *args])

    def _wait(self, what: str, probe: Callable[[], object], timeout_s: float) -> float:
        try:
            return self.m.wait(what, probe, timeout_s)
        except FaultSimError as exc:
            raise CheckFailed(str(exc)) from None

    def preflight(self) -> str:
        if self.m.live_mode(self.host, self.m.token) is not False:
            raise RefusedError(f"{self.host.name} must report live_mode false before the check")
        worker = canary_worker(STACK / "targets" / "agents.json", self.host)
        if not self.env_file.is_file():
            raise CheckFailed(f"{self.env_file} is missing; copy .env.example and fill it in")
        self.report.add(
            "PASS", "preflight", f"live_mode false on {self.host.name}, worker {worker}"
        )
        return worker

    def stack_up(self) -> None:
        done = self._compose("up", "-d")
        self.report.save("up.log", done.stdout + done.stderr)
        if done.returncode:
            raise CheckFailed(f"compose up exited {done.returncode}: {done.stderr.strip()[-300:]}")
        for name, url in (
            ("prometheus", f"http://127.0.0.1:{PROMETHEUS}/-/ready"),
            ("alertmanager", f"http://127.0.0.1:{ALERTMANAGER}/-/ready"),
            ("grafana", f"http://127.0.0.1:{GRAFANA}/api/health"),
        ):
            self._wait(f"{name} not ready", lambda url=url: self.m.http_ok(url), READY_S)
        self.report.add("PASS", "stack", "prometheus, alertmanager and grafana are ready")

    def listeners(self) -> None:
        done = self.m.run(["ss", "-ltn"])
        self.report.save("listeners.txt", done.stdout)
        problems = listener_problems(done.stdout) if done.returncode == 0 else [done.stderr]
        if problems:
            raise CheckFailed("; ".join(problems))
        self.report.add("PASS", "listeners", "9090, 9093, 3000 on 127.0.0.1 or Tailscale only")

    def target(self) -> None:
        instance = f"{self.host.address}:{self.host.port}"
        took = self._wait(
            f"{instance} not up in Prometheus",
            lambda: self.m.prometheus.target_up(instance),
            TARGET_UP_S,
        )
        self.report.add("PASS", "scrape", f"canary {instance} up after {took:g} s")

    def fault_sim(self) -> None:
        code = "from mlc.observability.fault_sim import main; main()"
        done = self.m.run([sys.executable, "-c", code, "--out", str(self.report.out / "fault-sim")])
        self.report.save("fault-sim.log", done.stdout + done.stderr)
        if done.returncode:
            raise CheckFailed(f"mlc-fault-sim exited {done.returncode}; see fault-sim.log")
        self.report.add("PASS", "fault-sim", "every simulated fault fired and resolved")

    def _sends_rose(self, before: PhoneSends) -> bool:
        now = self.m.sends()
        if now.failed > before.failed:
            raise CheckFailed(f"alertmanager failed {now.failed - before.failed:g} phone send(s)")
        return now.total > before.total

    def _require_healthy_bot(self, worker: str) -> None:
        failure = self.m.agent_failure(self.host, self.m.token)
        if failure:
            raise CheckFailed(f"bot on {self.host.name} is not healthy before the stop: {failure}")
        firing = self.m.prometheus.host_alerts(worker, "firing") & BOT_DOWN_ALERTS
        if firing:
            names = ", ".join(sorted(firing))
            raise CheckFailed(f"{names} already firing for {worker} before the stop")
        recent = self.m.prometheus.recent_alerts(worker, RECENT_S) & BOT_DOWN_ALERTS
        if recent:
            names = ", ".join(sorted(recent))
            raise CheckFailed(
                f"{names} fired for {worker} in the last {RECENT_S:g} s and its RESOLVED send "
                "may still be pending; run the check again later"
            )

    def real_alert(self, worker: str) -> None:
        self._require_healthy_bot(worker)
        before = self.m.sends()
        self.bot_stopped = True
        rc = self.m.ansible.stop_bot(self.host.name)
        self.report.save("bot-journal-stop.txt", self.m.ansible.bot_journal(self.host.name))
        if rc:
            raise CheckFailed(f"stopping moonlight-bot on {self.host.name} exited {rc}")
        fired = self._wait(
            f"no bot-down alert firing for {worker}",
            lambda: self.m.prometheus.host_alerts(worker, "firing") & BOT_DOWN_ALERTS,
            FIRE_S,
        )
        self._wait("phone FIRING send", lambda: self._sends_rose(before), SEND_S)
        self.report.add(
            "PASS", "alert", f"bot-down alert fired after {fired:g} s; the hub accepted it"
        )
        sent = self.m.sends()
        self.start_bot()
        self._wait(
            f"bot-down alert still firing for {worker}",
            lambda: not self.m.prometheus.host_alerts(worker, "firing") & BOT_DOWN_ALERTS,
            RESOLVE_S,
        )
        self._wait("phone RESOLVED send", lambda: self._sends_rose(sent), RESOLVED_SEND_S)
        self.report.add("PASS", "resolve", "alert resolved; the hub accepted the RESOLVED message")

    def start_bot(self) -> None:
        if not self.bot_stopped:
            return
        rc = self.m.ansible.start_bot(self.host.name)
        self.report.save("bot-journal-start.txt", self.m.ansible.bot_journal(self.host.name))
        if rc:
            raise CheckFailed(f"starting moonlight-bot on {self.host.name} exited {rc}")
        took = self._wait(
            f"{self.host.name} /health and /state not passing",
            lambda: self.m.agent_failure(self.host, self.m.token) is None,
            BOT_BACK_S,
        )
        self.bot_stopped = False
        self.report.add(
            "PASS", "bot", f"moonlight-bot running again, /state passes after {took:g} s"
        )

    def survival(self) -> None:
        done = self.m.run(["systemctl", "is-enabled", "docker"])
        try:
            services = yaml.safe_load((STACK / "compose.yml").read_text())["services"]
            policies = {name: svc.get("restart") for name, svc in services.items()}
        except (OSError, yaml.YAMLError, LookupError, TypeError, AttributeError) as exc:
            policies = {"compose.yml": f"unreadable: {exc}"}
        ok = done.stdout.strip() == "enabled" and set(policies.values()) == {"unless-stopped"}
        status = "PASS" if ok else "FAIL"
        self.report.add(
            status, "wsl-restart", f"docker {done.stdout.strip() or 'unknown'}, restart {policies}"
        )


def issue_comment(report: Report, ok: bool) -> str:
    verdict = "passed" if ok else "FAILED"
    body = "\n".join(report.lines)
    return (
        f"`mlc-canary-check` {verdict}. live_mode stayed false; no game input was sent.\n\n"
        f"```\n{body}\n```\n\nEvidence folder: `{report.out}` (listeners.txt, up.log, "
        "bot journals, fault-sim report).\n"
        "Rollback: `docker compose -f infra/observability/compose.yml down`.\n"
    )


def check(args: argparse.Namespace, machine: Machine, host: Host, report: Report) -> int:
    run = CanaryCheck(machine, host, args.env_file, report)
    code = 1
    try:
        worker = run.preflight()
        run.stack_up()
        run.listeners()
        run.target()
        if not args.skip_fault_sim:
            run.fault_sim()
        run.real_alert(worker)
        code = 0
    except RefusedError as exc:
        report.add("REFUSED", "preflight", str(exc))
        code = 2
    except (CheckFailed, OSError, ValueError, KeyError) as exc:
        report.add("FAIL", "check", str(exc))
    except (KeyboardInterrupt, TerminatedError) as exc:
        report.add("FAIL", "check", "interrupted")
        code = 130 if isinstance(exc, KeyboardInterrupt) else 143
    finally:
        try:
            run.start_bot()
        except (CheckFailed, OSError) as exc:
            report.add("FAIL", "bot", f"{exc}; start moonlight-bot on {host.name} by hand")
            code = code or 1
    if code != 2:
        run.survival()
    report.save("summary.txt", "\n".join(report.lines) + "\n")
    report.save("issue-comment.md", issue_comment(report, code == 0))
    print(f"mlc-canary-check: evidence in {report.out}", flush=True)
    return code


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mlc-canary-check",
        description="Run the observability stack and prove a real alert from the canary (#319).",
    )
    p.add_argument(
        "--inventory",
        type=Path,
        default=Path(os.environ.get("MLC_INVENTORY", "infra/ansible/inventory.yml")),
    )
    p.add_argument("--env-file", type=Path, default=STACK / ".env")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--skip-fault-sim", action="store_true")
    return p.parse_args(argv)


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        refuse_live_env(os.environ)
        require_checkout()
    except RefusedError as exc:
        print(f"mlc-canary-check: refused: {exc}", file=sys.stderr)
        return 2
    token = os.environ.get("MLC_TOKEN", "")
    if not token:
        print(
            "mlc-canary-check: MLC_TOKEN is not set; it is needed to read /state", file=sys.stderr
        )
        return 2
    try:
        host = rollout_order(args.inventory)[0]
    except (OSError, LookupError, ValueError) as exc:
        print(f"mlc-canary-check: {exc}", file=sys.stderr)
        return 2
    out = args.out or REPO / ".verify-evidence" / f"canary-check-{time.strftime('%Y%m%d-%H%M%S')}"
    out.mkdir(parents=True, exist_ok=True)
    ansible = Ansible(args.inventory.resolve(), (REPO / "infra" / "ansible").resolve())
    with sigterm_raises():
        return check(args, Machine(ansible, token), host, Report(out))


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))
