import subprocess
import sys
import time
from datetime import UTC, datetime

import yaml
from test_observability_telegram import (  # noqa: F401 - reuse fixture
    BOT_TOKEN,
    CHAT_ID,
    RENDER,
    alert,
    alertmanager_bin,
    api,
    assert_no_token,
    fake_telegram,
    render,
    running_alertmanager,
    secrets_dir,
    wait_for,
)


def no_token_path_template(tmp_path):
    template = tmp_path / "template.yml"
    template.write_text(
        "route:\n  receiver: telegram\n"
        "receivers:\n  - name: telegram\n    telegram_configs:\n"
        "      - chat_id: ${MLC_TELEGRAM_CHAT_ID}\n"
    )
    return template


def test_render_without_any_token_path_fails_cleanly(tmp_path):
    out = tmp_path / "out" / "alertmanager.yml"
    result = subprocess.run(  # noqa: S603 - fixed script path from the repo
        [
            sys.executable,
            str(RENDER),
            "--out",
            str(out),
            "--template",
            str(no_token_path_template(tmp_path)),
        ],
        env={"PATH": "/usr/bin:/bin", "MLC_TELEGRAM_CHAT_ID": CHAT_ID},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "bot_token_file" in result.stderr
    assert not out.exists()


def stable_count(messages, at_least, settle=3.0, timeout=40):
    wait_for(f"{at_least} messages", lambda: len(messages) >= at_least, timeout)
    seen, since = len(messages), time.monotonic()
    while time.monotonic() - since < settle:
        if len(messages) != seen:
            seen, since = len(messages), time.monotonic()
        time.sleep(0.2)
    return seen


def fast_config(tmp_path, telegram_url):
    token, out = secrets_dir(tmp_path)
    result = render(
        out,
        MLC_TELEGRAM_CHAT_ID=CHAT_ID,
        MLC_TELEGRAM_BOT_TOKEN_FILE=str(token),
        MLC_TELEGRAM_API=telegram_url,
    )
    assert result.returncode == 0, result.stderr
    config = yaml.safe_load(out.read_text())
    config["route"] |= {"group_wait": "1s", "group_interval": "1s"}
    out.write_text(yaml.safe_dump(config, sort_keys=False, width=1000))
    storage = tmp_path / "data"
    storage.mkdir()
    return out, storage


def test_reposted_firing_alert_sends_no_second_message(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_telegram() as (telegram_url, messages):
        out, storage = fast_config(tmp_path, telegram_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            for _ in range(5):
                api(port, "/api/v2/alerts", [alert("BotDown", "worker-1", "critical")])
            assert stable_count(messages, 1) == 1, messages
            assert messages[0]["text"] == "FIRING worker-1: BotDown (critical)"
            assert_no_token(log.read_text())


def test_resolving_one_alert_of_a_host_never_reports_it_as_firing(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_telegram() as (telegram_url, messages):
        out, storage = fast_config(tmp_path, telegram_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            api(
                port,
                "/api/v2/alerts",
                [
                    alert("BotDown", "worker-1", "critical"),
                    alert("DiskFull", "worker-1", "warning"),
                ],
            )
            both = "FIRING worker-1: BotDown (critical), DiskFull (warning)"
            wait_for("both alerts firing", lambda: any(m["text"] == both for m in messages))
            before = stable_count(messages, 1)
            assert messages[before - 1]["text"] == both, messages
            api(
                port,
                "/api/v2/alerts",
                [alert("DiskFull", "worker-1", "warning", ends=datetime.now(UTC))],
            )
            count = stable_count(messages, before + 1)
            later = [m["text"] for m in messages[before:count]]
            assert later, messages
            for text in later:
                if text.startswith("FIRING"):
                    assert "DiskFull" not in text, later
            assert any("RESOLVED" in t and "DiskFull" in t for t in later), later
            assert BOT_TOKEN not in log.read_text()
