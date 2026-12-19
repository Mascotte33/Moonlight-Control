from __future__ import annotations

import argparse
import math
import signal
from pathlib import Path

import zmq

from mlc.conformance.checks import suite
from mlc.conformance.client import BotClient, CheckFailed, LiveModeOn
from mlc.conformance.early_term import terminated_early
from mlc.sim.fake_bot import default_runtime_dir

INTERRUPTED = 130
TERMINATED = 143
NOT_PAUSED = 3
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
    values = [args.timeout] + ([] if args.pc_silent_after is None else [args.pc_silent_after])
    if not all(math.isfinite(v) and v > 0 for v in values):
        p.error("--timeout and --pc-silent-after must be finite and positive")
    return args


class Terminated(Exception):
    pass


def _terminate(signum: int, frame: object) -> None:
    raise Terminated


def leave_paused(client: BotClient) -> bool:
    previous = {sig: signal.signal(sig, signal.SIG_IGN) for sig in (signal.SIGINT, signal.SIGTERM)}
    sent_before = len(client.sent)
    try:
        reply = client.command("pause")
        if reply["ok"] is not True:
            raise CheckFailed(f"ok:false ({reply.get('error')})")
        client.wait_for(lambda s: s["bot"]["state"] in HALTED, "state=paused")
    except LiveModeOn:
        if len(client.sent) > sent_before:
            print("SKIP  final pause: sent, then live_mode was on; not confirmed", flush=True)
        else:
            print("SKIP  final pause: live_mode is on, pause not sent", flush=True)
        return True
    except CheckFailed as exc:
        print(f"FAIL  final pause: {exc}", flush=True)
        return False
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    print("PASS  final pause: bot left paused", flush=True)
    return True


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        client = BotClient(
            args.state_endpoint, args.command_endpoint, args.state_file, args.timeout
        )
    except zmq.ZMQError as exc:
        print(f"FAIL  endpoints: {exc}; no command sent", flush=True)
        return 2
    previous_term = signal.getsignal(signal.SIGTERM)
    failed = 0
    code = 0
    try:
        signal.signal(signal.SIGTERM, _terminate)
        if terminated_early():
            raise Terminated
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
    except Terminated:
        print("TERMINATED", flush=True)
        code = TERMINATED
    finally:
        paused = leave_paused(client)
        signal.signal(signal.SIGTERM, previous_term)
        client.close()
    if code:
        return code if paused else NOT_PAUSED
    if not paused:
        failed += 1
    print(f"{'FAIL' if failed else 'PASS'}  {failed} check(s) failed", flush=True)
    return 1 if failed else 0
