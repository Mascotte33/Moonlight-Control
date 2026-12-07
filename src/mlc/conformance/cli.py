from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

from mlc.conformance.checks import suite
from mlc.conformance.client import BotClient, CheckFailed, LiveModeOn
from mlc.sim.fake_bot import default_runtime_dir

INTERRUPTED = 130
HALTED = ("paused", "stopped")


def parse(argv: list[str] | None) -> argparse.Namespace:
    run_dir = default_runtime_dir()
    p = argparse.ArgumentParser(
        prog="mlc-contract-check", description="Prove a running bot obeys contract/."
    )
    p.add_argument("--state-endpoint", default=f"ipc://{run_dir}/telemetry")
    p.add_argument("--command-endpoint", default=f"ipc://{run_dir}/command")
    p.add_argument("--state-file", type=Path, default=run_dir / "state.json")
    p.add_argument("--timeout", type=float, default=5.0, help="seconds to wait for any reply")
    p.add_argument("--pc-silent-after", type=float, default=None, help="dead-man check, seconds")
    args = p.parse_args(argv)
    if args.timeout <= 0 or (args.pc_silent_after is not None and args.pc_silent_after <= 0):
        p.error("--timeout and --pc-silent-after must be positive")
    return args


def leave_paused(client: BotClient) -> bool:
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        reply = client.command("pause")
        if reply["ok"] is not True:
            raise CheckFailed(f"ok:false ({reply.get('error')})")
        client.wait_for(lambda s: s["bot"]["state"] in HALTED, "state=paused")
    except LiveModeOn:
        print("SKIP  final pause: live_mode is on, no further command sent", flush=True)
        return True
    except CheckFailed as exc:
        print(f"FAIL  final pause: {exc}", flush=True)
        return False
    finally:
        signal.signal(signal.SIGINT, previous)
    print("PASS  final pause: bot left paused", flush=True)
    return True


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    client = BotClient(args.state_endpoint, args.command_endpoint, args.state_file, args.timeout)
    failed = 0
    code = 0
    try:
        for index, (name, check) in enumerate(suite(args.pc_silent_after)):
            try:
                check(client)
            except LiveModeOn as exc:
                print(f"FAIL  {name}: {exc}", flush=True)
                failed += 1
                break
            except CheckFailed as exc:
                print(f"FAIL  {name}: {exc}", flush=True)
                failed += 1
                if index == 0:
                    break
                continue
            print(f"PASS  {name}", flush=True)
    except KeyboardInterrupt:
        print("INTERRUPTED", flush=True)
        code = INTERRUPTED
    finally:
        paused = leave_paused(client)
        client.close()
    if code:
        return code
    if not paused:
        failed += 1
    print(f"{'FAIL' if failed else 'PASS'}  {failed} check(s) failed", flush=True)
    return 1 if failed else 0


def run() -> None:
    sys.exit(main())
