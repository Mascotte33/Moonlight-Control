from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

IMAGE = (
    "prom/prometheus:v3.5.0@sha256:63805ebb8d2b3920190daf1cb14a60871b16fd38bed42b857a3182bc621f4996"
)
OBS = Path(__file__).resolve().parents[2] / "infra" / "observability"
TOKEN_IN_CONTAINER = "/run/secrets/mlc-agent-token"  # noqa: S105 - a path, not a token


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    exe = shutil.which("docker") or "docker"
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True)  # noqa: S603 - fixed argv, no shell
    except OSError as exc:
        return subprocess.CompletedProcess([exe, *args], 127, "", f"{exe}: {exc}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def mounts(work: Path) -> list[str]:
    return [
        "-v",
        f"{OBS / 'prometheus.yml'}:/etc/prometheus/prometheus.yml:ro",
        "-v",
        f"{work / 'targets'}:/etc/prometheus/targets:ro",
        "-v",
        f"{OBS / 'rules'}:/etc/prometheus/rules:ro",
        "-v",
        f"{work / 'token'}:{TOKEN_IN_CONTAINER}:ro",
    ]


def get(base: str, path: str, **params: str) -> dict:
    url = f"{base}{path}?{urllib.parse.urlencode(params)}" if params else f"{base}{path}"
    with urllib.request.urlopen(url, timeout=5) as reply:  # noqa: S310 - local http URL built here
        return json.loads(reply.read())


def wait_for(what: str, probe, timeout: float = 90.0):
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        try:
            last = probe()
        except OSError as exc:
            last = exc
        else:
            if last:
                return last
        time.sleep(0.5)
    raise SystemExit(f"timed out waiting for {what}: {last!r}")


def active(base: str) -> list[dict]:
    return get(base, "/api/v1/targets", state="active")["data"]["activeTargets"]


def reload_stamp(base: str) -> str:
    return get(base, "/api/v1/status/runtimeinfo")["data"]["lastConfigTime"]


def write_targets(path: Path, entries: list) -> None:
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(entries, indent=2))
    staged.chmod(0o644)
    staged.replace(path)


def save(out: Path, name: str, data: object) -> None:
    (out / f"{name}.json").write_text(json.dumps(data, indent=2, default=str))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--agent", default="127.0.0.1:9")
    parser.add_argument("--token-file", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="mlc-prom-"))
    work.chmod(0o755)
    (work / "targets").mkdir(mode=0o755)
    shutil.copy(OBS / "targets" / "agents.json", work / "targets" / "agents.json")
    (work / "targets" / "agents.json").chmod(0o644)
    token = args.token_file.read_text().strip() if args.token_file else secrets.token_hex(32)
    (work / "token").write_text(token)
    (work / "token").chmod(0o644)
    name = f"mlc-prom-{secrets.token_hex(4)}"
    try:
        promtool = "/etc/prometheus/prometheus.yml"
        check = docker(
            "run",
            "--rm",
            *mounts(work),
            "--entrypoint",
            "promtool",
            IMAGE,
            "check",
            "config",
            promtool,
        )
        save(
            args.out,
            "promtool",
            {"rc": check.returncode, "stdout": check.stdout, "stderr": check.stderr},
        )
        print(check.stdout + check.stderr)
        if check.returncode:
            return 1
        for label, argv in (
            ("promtool-rules", ["check", "rules", "/etc/prometheus/rules/mlc.yml"]),
            ("promtool-rules-test", ["test", "rules", "/etc/prometheus/rules/mlc.test.yml"]),
        ):
            rules = docker("run", "--rm", *mounts(work), "--entrypoint", "promtool", IMAGE, *argv)
            save(
                args.out,
                label,
                {"rc": rules.returncode, "stdout": rules.stdout, "stderr": rules.stderr},
            )
            print(rules.stdout + rules.stderr)
            if rules.returncode:
                return 1
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        started = docker(
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "host",
            *mounts(work),
            IMAGE,
            "--config.file=/etc/prometheus/prometheus.yml",
            f"--web.listen-address=127.0.0.1:{port}",
            "--storage.tsdb.path=/prometheus",
        )
        if started.returncode:
            print(f"FAIL: prometheus did not start: {started.stderr}", file=sys.stderr)
            return 1
        before = wait_for("the example target", lambda: active(base))
        stamp = reload_stamp(base)
        save(args.out, "targets-before", before)
        entries = json.loads((work / "targets" / "agents.json").read_text())
        entries.append({"targets": [args.agent], "labels": {"worker": "worker-added"}})
        write_targets(work / "targets" / "agents.json", entries)
        added_at = time.monotonic()

        def added_scraped() -> dict | None:
            for target in active(base):
                if target["labels"].get("instance") == args.agent and target["health"] != "unknown":
                    return target
            return None

        added = wait_for("the added target to be scraped", added_scraped)
        after = active(base)
        report = {
            "added_target": added,
            "seconds_to_first_scrape": round(time.monotonic() - added_at, 1),
            "active_instances": sorted(t["labels"]["instance"] for t in after),
            "reload_stamp_before": stamp,
            "reload_stamp_after": reload_stamp(base),
            "scrape_url": added["scrapeUrl"],
            "job": added["labels"]["job"],
        }
        save(args.out, "targets-after", report)
        print(json.dumps(report, indent=2))
        failures = []
        if report["reload_stamp_before"] != report["reload_stamp_after"]:
            failures.append("config was reloaded")
        if report["scrape_url"] != f"http://{args.agent}/metrics" or report["job"] != "mlc-agent":
            failures.append("wrong scrape url or job")
        if len(after) != len(before) + 1:
            failures.append("target count did not grow by one")
        if "401" in added.get("lastError", ""):
            failures.append("agent refused the token")
        if token in json.dumps([before, after]):
            failures.append("token visible in the targets API")
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1 if failures else 0
    finally:
        logs = docker("logs", name)
        (args.out / "prometheus.log").write_text(logs.stdout + logs.stderr)
        docker("rm", "-f", name)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    os.umask(0o022)
    sys.exit(main())
