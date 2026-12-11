import json
import time

import pytest
from conformance_bot import StubBot

from mlc.conformance import checks
from mlc.conformance.cli import main
from mlc.sim.fake_bot import FakeBot

FAST = ["--timeout", "0.4"]


def run(stub: StubBot, capsys, *extra: str) -> tuple[int, str, float]:
    started = time.monotonic()
    code = main([*stub.args, *FAST, *extra])
    return code, capsys.readouterr().out, time.monotonic() - started


def ok_reply(raw: bytes, bot: FakeBot) -> bytes:
    req = json.loads(raw)
    reply = {"schema_version": 1, "id": req.get("id", ""), "ok": True}
    if req.get("cmd") == "get_snapshot":
        reply["snapshot"] = bot.step()
    return json.dumps(reply).encode()


def test_stub_running_fake_bot_logic_passes_every_check(capsys, ipc_root):
    with StubBot(ipc_root, FakeBot(pc_silent_after_s=0.6)) as stub:
        code, out, _ = run(stub, capsys, "--pc-silent-after", "0.6")
    assert code == 0, out
    assert "FAIL" not in out
    assert out.count("PASS") == 13
    assert stub.bot.state == "paused"
    assert stub.commands()[-1] == "pause"


def test_resume_refused_while_tripped_is_conformant(capsys, ipc_root):
    with StubBot(ipc_root, FakeBot(scenario="black_frame")) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 0, out
    assert "PASS  resume -> running (or refused while a rule is tripped)" in out


def test_nothing_listening_fails_with_timeout_not_hang(capsys, ipc_root):
    stub = StubBot(ipc_root)
    code, out, took = run(stub, capsys)
    assert code == 1
    assert "FAIL  published snapshot" in out and "no snapshot published within 0.4 s" in out
    assert "FAIL  final pause: no reply to 'pause' within 0.4 s" in out
    assert "Traceback" not in out
    assert took < 3


def test_garbage_publisher_fails(capsys, ipc_root):
    with StubBot(ipc_root, publish=lambda snap: b"\x00garbage") as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "state endpoint sent non-JSON" in out


def test_snapshot_breaking_state_schema_fails(capsys, ipc_root):
    def no_vitals(snap):
        return json.dumps({k: v for k, v in snap.items() if k != "vitals"}).encode()

    with StubBot(ipc_root, publish=no_vitals) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "breaks state.v1" in out


def test_silent_command_endpoint_fails_every_command_check_quickly(capsys, ipc_root):
    with StubBot(ipc_root, reply=lambda raw, bot: None) as stub:
        code, out, took = run(stub, capsys)
    assert code == 1
    assert "FAIL  heartbeat replies ok (command.v1): no reply to 'heartbeat' within 0.4 s" in out
    assert "PASS  published snapshot" in out
    assert "Traceback" not in out
    assert took < 10


def test_garbage_reply_fails(capsys, ipc_root):
    with StubBot(ipc_root, reply=lambda raw, bot: b"garbage") as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "reply to 'heartbeat' is not JSON" in out


def test_reply_breaking_command_schema_fails(capsys, ipc_root):
    with StubBot(
        ipc_root, reply=lambda raw, bot: b'{"schema_version": 1, "id": "x", "ok": "yes"}'
    ) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "breaks command.v1" in out


def test_reply_with_wrong_id_fails(capsys, ipc_root):
    with StubBot(
        ipc_root, reply=lambda raw, bot: b'{"schema_version": 1, "id": "other", "ok": true}'
    ) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "does not match" in out


def test_bot_accepting_invalid_and_wrong_version_commands_fails(capsys, ipc_root):
    with StubBot(ipc_root, reply=ok_reply) as stub:
        code, out, _ = run(stub, capsys, "--timeout", "2")
    assert code == 1
    assert "FAIL  invalid command gets ok:false" in out
    assert "FAIL  wrong schema_version gets ok:false" in out


@pytest.mark.parametrize(
    ("ignored", "line"),
    [
        ("pause", "FAIL  pause -> paused: no snapshot showed state=paused"),
        ("stop", "FAIL  stop -> stopped: no snapshot showed state=stopped"),
        ("estop", "FAIL  estop -> stopped: no snapshot showed state=stopped"),
    ],
)
def test_bot_ignoring_a_command_fails(capsys, ignored, line, ipc_root):
    def ignore(raw, bot):
        if json.loads(raw).get("cmd") == ignored:
            return ok_reply(raw, bot)
        return json.dumps(bot.handle(json.loads(raw))).encode()

    with StubBot(ipc_root, reply=ignore) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert line in out


def test_bot_ignoring_final_pause_fails_the_run(capsys, ipc_root):
    def ignore_pause(raw, bot):
        if json.loads(raw).get("cmd") == "pause":
            bot.state = "running"
            return ok_reply(raw, bot)
        return json.dumps(bot.handle(json.loads(raw))).encode()

    with StubBot(ipc_root, reply=ignore_pause) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "FAIL  final pause: no snapshot showed state=paused" in out


def test_garbage_snapshot_mid_run_is_reported_not_hidden(capsys, ipc_root):
    sent = []

    def garbage_after_pause(snap):
        if sent and sent[-1] == "pause":
            return b"\x00garbage"
        return json.dumps(snap).encode()

    def track(raw, bot):
        sent.append(json.loads(raw).get("cmd"))
        return json.dumps(bot.handle(json.loads(raw))).encode()

    with StubBot(ipc_root, publish=garbage_after_pause, reply=track) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "FAIL  pause -> paused: state endpoint sent non-JSON" in out


def test_resume_refused_without_tripped_rule_fails(capsys, ipc_root):
    def refuse_resume(raw, bot):
        req = json.loads(raw)
        if req.get("cmd") == "resume":
            reply = {"schema_version": 1, "id": req["id"], "ok": False, "error": "no"}
            return json.dumps(reply).encode()
        return json.dumps(bot.handle(req)).encode()

    with StubBot(ipc_root, reply=refuse_resume) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "but no safety rule is tripped" in out


def test_bot_without_dead_man_fails_dead_man_check(capsys, ipc_root):
    with StubBot(ipc_root, FakeBot()) as stub:
        code, out, _ = run(stub, capsys, "--pc-silent-after", "0.3")
    assert code == 1
    assert "FAIL  dead-man: silent 0.3 s -> pc_silent and paused" in out


def test_live_mode_on_first_snapshot_sends_no_command(capsys, ipc_root):
    with StubBot(ipc_root, FakeBot(live_mode=True)) as stub:
        code, out, _ = run(stub, capsys)
        time.sleep(0.2)
    assert code == 1
    assert stub.received == []
    assert "live_mode: true; refusing to send any command" in out
    assert "SKIP  final pause: live_mode is on" in out


def test_live_mode_turning_on_mid_run_stops_all_commands(capsys, ipc_root):
    def flip_on_heartbeat(raw, bot):
        req = json.loads(raw)
        reply = bot.handle(req)
        if req.get("cmd") == "heartbeat":
            bot.live_mode = True
        return json.dumps(reply).encode()

    with StubBot(ipc_root, reply=flip_on_heartbeat) as stub:
        code, out, _ = run(stub, capsys)
        time.sleep(0.2)
    assert code == 1
    assert stub.commands() == ["heartbeat", "get_snapshot"]
    assert stub.bot.live_mode is True


@pytest.mark.parametrize("target", ["invalid_command", "pause", "dead_man", "estop"])
def test_ctrl_c_mid_run_leaves_bot_paused(capsys, monkeypatch, target, ipc_root):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    if target == "dead_man":
        monkeypatch.setattr(checks, "dead_man", lambda s: interrupt)
    else:
        monkeypatch.setattr(checks, target, interrupt)
    with StubBot(ipc_root) as stub:
        code, out, _ = run(stub, capsys, "--pc-silent-after", "5")
    assert code == 130
    assert "INTERRUPTED" in out and "PASS  final pause: bot left paused" in out
    assert stub.commands()[-1] == "pause"
    assert stub.bot.state == "paused"


def test_final_pause_refused_fails_the_run(capsys, ipc_root):
    def refuse_last_pause(raw, bot):
        req = json.loads(raw)
        if req.get("cmd") == "pause" and req["id"] != "conformance-1" and bot.state == "stopped":
            return json.dumps(
                {"schema_version": 1, "id": req["id"], "ok": False, "error": "no"}
            ).encode()
        return json.dumps(bot.handle(req)).encode()

    with StubBot(ipc_root, reply=refuse_last_pause) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "FAIL  final pause: ok:false (no)" in out
    assert "FAIL  1 check(s) failed" in out


def test_rule_tripping_during_invalid_command_checks_is_not_blamed_on_the_command(capsys, ipc_root):
    def trip_on_wrong_version(raw, bot):
        req = json.loads(raw)
        if req.get("schema_version") != 1:
            bot.scenario = "black_frame"
        return json.dumps(bot.handle(req)).encode()

    with StubBot(ipc_root, reply=trip_on_wrong_version) as stub:
        code, out, _ = run(stub, capsys)
    assert "PASS  wrong schema_version gets ok:false, bot keeps running" in out, out
    assert code == 0, out


def test_bot_pausing_on_wrong_version_without_a_rule_still_fails(capsys, ipc_root):
    def pause_on_wrong_version(raw, bot):
        req = json.loads(raw)
        reply = bot.handle(req)
        if req.get("schema_version") != 1:
            bot.state = "paused"
        return json.dumps(reply).encode()

    with StubBot(ipc_root, reply=pause_on_wrong_version) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 1
    assert "FAIL  wrong schema_version gets ok:false, bot keeps running: state changed" in out


def test_ctrl_c_with_failed_final_pause_returns_not_paused_code(capsys, monkeypatch, ipc_root):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    def refuse_pause(raw, bot):
        req = json.loads(raw)
        if req.get("cmd") == "pause":
            reply = {"schema_version": 1, "id": req["id"], "ok": False, "error": "no"}
            return json.dumps(reply).encode()
        return json.dumps(bot.handle(req)).encode()

    monkeypatch.setattr(checks, "stop", interrupt)
    with StubBot(ipc_root, reply=refuse_pause) as stub:
        code, out, _ = run(stub, capsys)
    assert code == 3
    assert "INTERRUPTED" in out and "FAIL  final pause: ok:false (no)" in out


def test_live_mode_seen_after_final_pause_was_sent_says_so(capsys, ipc_root):
    def live_on_last_pause(raw, bot):
        req = json.loads(raw)
        was_stopped = bot.state == "stopped"
        reply = bot.handle(req)
        if req.get("cmd") == "pause" and was_stopped:
            bot.live_mode = True
        return json.dumps(reply).encode()

    with StubBot(ipc_root, reply=live_on_last_pause) as stub:
        code, out, _ = run(stub, capsys)
    assert "SKIP  final pause: sent, then live_mode was on; not confirmed" in out, out


@pytest.mark.parametrize("which", ["--state-endpoint", "--command-endpoint"])
def test_malformed_endpoint_is_reported_with_exit_2(capsys, which, ipc_root):
    stub = StubBot(ipc_root)
    args = list(stub.args)
    args[args.index(which) + 1] = "bogus"
    code = main([*args, *FAST])
    out = capsys.readouterr().out
    assert code == 2
    assert out.startswith("FAIL  endpoints:") and "no command sent" in out
