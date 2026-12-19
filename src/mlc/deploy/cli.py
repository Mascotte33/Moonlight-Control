from __future__ import annotations

import argparse
import math
import os
import re
import sys
from pathlib import Path

from mlc.deploy.ansible_run import PLAYBOOKS, Ansible
from mlc.deploy.checks import reported_live_mode, wait_until_checked
from mlc.deploy.hosts import Host, rollout_order
from mlc.power.inventory import InventoryError

DEFAULT_INVENTORY = "infra/ansible/inventory.yml"
DEFAULT_PLAYBOOK_DIR = "infra/ansible"


def release_ref(text: str) -> str:
    if not text or text.startswith("-") or any(c.isspace() or not c.isprintable() for c in text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a git ref")
    return text


def agent_sha(text: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a 40-character lowercase commit sha")
    return text


def positive_seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} must be a finite number of seconds above 0")
    return value


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--inventory", type=Path, default=Path(os.environ.get("MLC_INVENTORY", DEFAULT_INVENTORY))
    )
    p.add_argument("--playbook-dir", type=Path, default=Path(DEFAULT_PLAYBOOK_DIR))


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mlc-deploy",
        description="Roll a bot or agent release to the canary laptop, check it, then the rest.",
    )
    commands = p.add_subparsers(dest="command", required=True)
    for kind in PLAYBOOKS:
        deploy = commands.add_parser(kind, help=f"deploy a {kind} release, canary first")
        deploy.add_argument("ref", type=agent_sha if kind == "agent" else release_ref)
        deploy.add_argument("--check-timeout", type=positive_seconds, default=120.0)
        _common(deploy)
    rollback = commands.add_parser("rollback", help="roll every host back to its previous release")
    rollback.add_argument("kind", choices=list(PLAYBOOKS))
    _common(rollback)
    return p.parse_args(argv)


def _fail(message: str, code: int = 1) -> int:
    print(f"mlc-deploy: {message}", file=sys.stderr, flush=True)
    return code


def _live_host(hosts: list[Host], token: str) -> Host | None:
    for host in hosts:
        live = reported_live_mode(host, token)
        if live is True:
            return host
        if live is None:
            print(f"mlc-deploy: {host.name}: could not read live_mode from /state", flush=True)
    return None


def deploy(args: argparse.Namespace, hosts: list[Host], token: str, ansible: Ansible) -> int:
    for host in hosts:
        live = _live_host(hosts, token)
        if live is not None:
            return _fail(f"refusing to deploy: {live.name} reports live_mode true")
        rc = ansible.deploy(args.command, host.name, args.ref)
        if rc != 0:
            failure = f"playbook: {PLAYBOOKS[args.command]} exited {rc}"
        elif args.command == "bot" and (rc := ansible.start_bot(host.name)) != 0:
            failure = f"start-bot: moonlight-bot start exited {rc}"
        else:
            failure = wait_until_checked(
                host, token, args.check_timeout, bot_optional=args.command == "agent"
            )
        if failure is not None:
            rc = ansible.rollback(args.command, host.name)
            outcome = (
                "rolled back"
                if rc == 0
                else f"rollback exited {rc}, so the new release stays installed"
            )
            return _fail(f"{host.name} failed check {failure}; {outcome}; stopped")
        print(f"mlc-deploy: {host.name} passed /health and /state", flush=True)
    print(f"mlc-deploy: {args.command} {args.ref} is on {', '.join(h.name for h in hosts)}")
    return 0


def rollback(args: argparse.Namespace, hosts: list[Host], ansible: Ansible) -> int:
    failed = [host.name for host in hosts if ansible.rollback(args.kind, host.name) != 0]
    if failed:
        return _fail(f"rollback failed on {', '.join(failed)}")
    print(f"mlc-deploy: {args.kind} rolled back on {', '.join(h.name for h in hosts)}")
    return 0


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    token = os.environ.get("MLC_TOKEN", "")
    if not token:
        return _fail("MLC_TOKEN is not set; it is needed to read /state", 2)
    try:
        hosts = rollout_order(args.inventory)
    except (OSError, InventoryError) as exc:
        return _fail(str(exc), 2)
    live = _live_host(hosts, token)
    if live is not None:
        return _fail(f"refusing to {args.command}: {live.name} reports live_mode true")
    ansible = Ansible(args.inventory.resolve(), args.playbook_dir.resolve())
    if args.command == "rollback":
        return rollback(args, hosts, ansible)
    return deploy(args, hosts, token, ansible)


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))
