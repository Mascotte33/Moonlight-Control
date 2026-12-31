from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

from mlc.hil.firmware_smoke import run_firmware_smoke
from mlc.hil.port_usage import (
    is_pty,
    only_own_open,
    own_open_counted,
    own_open_released,
    port_free,
)
from mlc.hil.preflight import live_mode_off, modemmanager_off, port_present, screen_unlocked
from mlc.hil.serial_line import SerialLine
from mlc.hil.sigterm import sigterm_raises

LOOPBACK = {"127.0.0.1", "localhost"}
EXIT_NOT_TESTED = 3


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mlc-hil-smoke", description="Hardware-in-the-loop smoke; never sends game input."
    )
    p.add_argument("--port", default="/dev/moonlight-arduino")
    p.add_argument("--agent", default="http://127.0.0.1:8787")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--timeout", type=float, default=2.0)
    p.add_argument(
        "--skip-session-checks",
        action="store_true",
        help="only for emulator runs without a desktop",
    )
    return p.parse_args(argv)


def probe_own_open(port: str, timeout_s: float) -> dict:
    usage = port_free(port)
    if not usage["ok"]:
        return usage
    with SerialLine(port, timeout_s):
        counted = own_open_counted(port)
    if not counted["ok"]:
        return counted
    released = own_open_released(port)
    return counted if released["ok"] else released


def run(args: argparse.Namespace) -> dict:
    if urlparse(args.agent).hostname not in LOOPBACK:
        raise SystemExit(f"mlc-hil-smoke: agent must be on 127.0.0.1, got {args.agent}")
    checks = [live_mode_off(args.agent), port_present(args.port)]
    if not args.skip_session_checks:
        checks += [modemmanager_off(), screen_unlocked()]
    transcript: list[dict] = []
    not_tested = None
    if checks[0]["ok"] and checks[1]["ok"]:
        emulator = args.skip_session_checks and is_pty(args.port)
        with sigterm_raises():
            usage = None if emulator else probe_own_open(args.port, args.timeout)
            if usage is None or usage["ok"]:
                with SerialLine(args.port, args.timeout) as line:
                    if usage is not None:
                        usage = only_own_open(args.port, usage["use_count"])
                    if usage is None or usage["ok"]:
                        transcript = run_firmware_smoke(line.exchange)
        if usage is not None:
            checks.append(usage)
            not_tested = usage["reason"]
    released = bool(transcript) and transcript[-1]["sent"] == "X" and transcript[-1]["ok"]
    ok = all(c["ok"] for c in checks) and bool(transcript) and all(t["ok"] for t in transcript)
    return {
        "ok": ok,
        "not_tested": not_tested,
        "released": released,
        "checks": checks,
        "firmware": transcript,
    }


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    report = run(args)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "hil-smoke.json").write_text(json.dumps(report, indent=2))
    for c in report["checks"]:
        word = "PASS" if c["ok"] else "NOT TESTED" if c.get("reason") else "FAIL"
        print(f"{word} {c['check']}: {c['detail']}")
    for t in report["firmware"]:
        print(
            f"{'PASS' if t['ok'] else 'FAIL'} > {t['sent']} < {t['reply']} (want {t['expected']})"
        )
    print(f"released: {report['released']}  evidence: {args.out / 'hil-smoke.json'}")
    if report["not_tested"]:
        print(f"not tested: {report['not_tested']}")
        if all(c["ok"] or c.get("reason") for c in report["checks"]):
            sys.exit(EXIT_NOT_TESTED)
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":  # pragma: no cover
    main()
