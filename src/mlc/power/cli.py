from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

from mlc.power.health_wait import wait_for_health
from mlc.power.inventory import InventoryError, host_vars
from mlc.power.magic_packet import WOL_PORT, MacAddressError, send_magic_packet

DEFAULT_INVENTORY = "infra/ansible/inventory.yml"


def positive_seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} must be a finite number of seconds above 0")
    return value


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mlc-power", description="Power control for Moonlight laptops."
    )
    commands = p.add_subparsers(dest="command", required=True)
    wake = commands.add_parser("wake", help="send a Wake-on-LAN magic packet and wait for /health")
    wake.add_argument("host")
    wake.add_argument(
        "--inventory",
        type=Path,
        default=Path(os.environ.get("MLC_INVENTORY", DEFAULT_INVENTORY)),
    )
    wake.add_argument("--timeout", type=positive_seconds, default=180.0)
    wake.add_argument("--broadcast", default="255.255.255.255")
    wake.add_argument("--wol-port", type=int, default=WOL_PORT)
    wake.add_argument("--agent-port", type=int, default=int(os.environ.get("MLC_PORT", "8787")))
    return p.parse_args(argv)


def wake(args: argparse.Namespace) -> int:
    try:
        found = host_vars(args.inventory, args.host)
    except (OSError, InventoryError) as exc:
        print(f"mlc-power: {exc}", file=sys.stderr)
        return 2
    mac = found.get("wol_mac")
    if not mac:
        print(
            f"mlc-power: host {args.host!r} has no wol_mac in {args.inventory}; "
            "add wol_mac: <aa:bb:cc:dd:ee:ff> to its inventory vars",
            file=sys.stderr,
        )
        return 2
    if not isinstance(mac, str):
        print(
            f"mlc-power: host {args.host!r}: wol_mac must be a quoted string, got {mac!r}; "
            "YAML reads an unquoted all-digit MAC as a number",
            file=sys.stderr,
        )
        return 2
    try:
        send_magic_packet(mac, args.broadcast, args.wol_port)
    except MacAddressError as exc:
        print(f"mlc-power: {args.host}: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(
            f"mlc-power: could not send to {args.broadcast}:{args.wol_port}: {exc}", file=sys.stderr
        )
        return 1
    address = found.get("ansible_host") or args.host
    url = f"http://{address}:{args.agent_port}/health"
    print(f"mlc-power: magic packet sent to {mac} via {args.broadcast}:{args.wol_port}")
    if wait_for_health(url, args.timeout):
        print(f"mlc-power: {args.host} is awake, {url} answered")
        return 0
    print(f"mlc-power: {url} did not answer within {args.timeout:g} s", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    sys.exit(wake(args))
