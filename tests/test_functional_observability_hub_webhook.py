import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest
import yaml
from test_observability_hub_webhook import (  # noqa: F401 - reuse fixture
    HUB_URL,
    RENDER,
    SECRET,
    alert,
    alertmanager_bin,
    api,
    fake_hub,
    render,
    running_alertmanager,
    said,
    secrets_dir,
    wait_for,
)


def test_render_without_a_hub_url_fails_cleanly(tmp_path):
    out = tmp_path / "out" / "alertmanager.yml"
    result = render(out)
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "MLC_HUB_URL" in result.stderr
    assert not out.exists()


def stable_count(messages, at_least, settle=3.0, timeout=40):
    wait_for(f"{at_least} messages", lambda: len(messages) >= at_least, timeout)
    seen, since = len(messages), time.monotonic()
    while time.monotonic() - since < settle:
        if len(messages) != seen:
            seen, since = len(messages), time.monotonic()
        time.sleep(0.2)
    return seen


def lines(messages: list[dict]) -> list[list[tuple[str, str]]]:
    return [[(status, name) for status, _, name, _ in said(m)] for m in messages]


def fast_config(tmp_path, hub_url):
    secret, out = secrets_dir(tmp_path)
    result = render(
        out,
        MLC_HUB_URL=hub_url,
        MLC_ALERTMANAGER_HUB_SECRET_FILE=str(secret),
    )
    assert result.returncode == 0, result.stderr
    config = yaml.safe_load(out.read_text())
    config["route"] |= {"group_wait": "1s", "group_interval": "1s"}
    out.write_text(yaml.safe_dump(config, sort_keys=False, width=1000))
    storage = tmp_path / "data"
    storage.mkdir()
    return out, storage


def test_reposted_firing_alert_sends_no_second_message(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_hub() as (hub_url, messages):
        out, storage = fast_config(tmp_path, hub_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            for _ in range(5):
                api(port, "/api/v2/alerts", [alert("BotDown", "worker-1", "critical")])
            assert stable_count(messages, 1) == 1, messages
            assert said(messages[0]) == [("firing", "worker-1", "BotDown", "critical")]
            assert SECRET not in log.read_text()


def test_resolving_one_alert_of_a_host_never_reports_it_as_firing(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_hub() as (hub_url, messages):
        out, storage = fast_config(tmp_path, hub_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            api(
                port,
                "/api/v2/alerts",
                [
                    alert("BotDown", "worker-1", "critical"),
                    alert("DiskFull", "worker-1", "warning"),
                ],
            )
            both = [("firing", "BotDown"), ("firing", "DiskFull")]
            wait_for("both alerts firing", lambda: both in lines(messages))
            before = stable_count(messages, 1)
            assert lines(messages)[before - 1] == both, messages
            api(
                port,
                "/api/v2/alerts",
                [alert("DiskFull", "worker-1", "warning", ends=datetime.now(UTC))],
            )
            count = stable_count(messages, before + 1)
            later = lines(messages[before:count])
            assert later, messages
            assert all(("firing", "DiskFull") not in m for m in later), later
            assert any(("resolved", "DiskFull") in m for m in later), later
            assert SECRET not in log.read_text()


def template_with_secret_path(tmp_path, value):
    template = tmp_path / "template.yml"
    template.write_text(
        "route:\n  receiver: phone\n"
        "receivers:\n  - name: phone\n    webhook_configs:\n"
        "      - url: ${MLC_HUB_URL}/api/alertmanager\n"
        f"        http_config:\n          authorization:\n            credentials_file: {value}\n"
    )
    return template


@pytest.mark.parametrize("value", ['""', "42", "[/etc/x]", "{a: b}", "null", "relative/secret"])
def test_render_refuses_a_non_absolute_secret_path(tmp_path, value):
    out = tmp_path / "out" / "alertmanager.yml"
    result = subprocess.run(  # noqa: S603 - fixed script path from the repo
        [
            sys.executable,
            str(RENDER),
            "--out",
            str(out),
            "--template",
            str(template_with_secret_path(tmp_path, value)),
        ],
        env={"PATH": "/usr/bin:/bin", "MLC_HUB_URL": HUB_URL},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "credentials_file must be an absolute path" in result.stderr
    assert not out.exists()


def test_resolving_last_two_of_three_splits_resolved_and_firing(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_hub() as (hub_url, messages):
        out, storage = fast_config(tmp_path, hub_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            names = [("BotDown", "critical"), ("DiskFull", "warning"), ("NoState", "warning")]
            api(port, "/api/v2/alerts", [alert(n, "worker-2", s) for n, s in names])
            fired = [("firing", name) for name, _ in names]
            wait_for("three firing", lambda: fired in lines(messages))
            before = stable_count(messages, 1)
            ended = datetime.now(UTC)
            api(
                port,
                "/api/v2/alerts",
                [alert(n, "worker-2", s, ends=ended) for n, s in names[1:]],
            )
            count = stable_count(messages, before + 1)
            later = lines(messages[before:count])
            assert later[-1] == [
                ("firing", "BotDown"),
                ("resolved", "DiskFull"),
                ("resolved", "NoState"),
            ], later
            assert SECRET not in log.read_text()


def test_resolving_every_alert_of_a_host_sends_only_resolved(tmp_path, alertmanager_bin):  # noqa: F811 - pytest fixture
    with fake_hub() as (hub_url, messages):
        out, storage = fast_config(tmp_path, hub_url)
        with running_alertmanager(alertmanager_bin, out, storage) as (port, log):
            names = [("BotDown", "critical"), ("DiskFull", "warning")]
            api(port, "/api/v2/alerts", [alert(n, "worker-3", s) for n, s in names])
            fired = [("firing", name) for name, _ in names]
            wait_for("both firing", lambda: fired in lines(messages))
            before = stable_count(messages, 1)
            ended = datetime.now(UTC)
            api(port, "/api/v2/alerts", [alert(n, "worker-3", s, ends=ended) for n, s in names])
            count = stable_count(messages, before + 1)
            later = lines(messages[before:count])
            assert later == [[("resolved", "BotDown"), ("resolved", "DiskFull")]], later
            assert SECRET not in log.read_text()
