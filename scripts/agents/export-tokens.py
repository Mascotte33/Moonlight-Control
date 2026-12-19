import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRANCH = "agent-data"
FILE = "tokens.jsonl"
SKIPPED_FILE = "skipped-ci-runs.json"
DEFAULT_CLONE = os.path.expanduser("~/.mlc-agent-data")
PUSH_ATTEMPTS = 3


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(cwd, *args, check=True):
    return subprocess.run(  # noqa: S603 fixed git argv, no shell
        ["git", *args],  # noqa: S607 git resolved from PATH by design
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )


def origin_url():
    return git(HERE, "remote", "get-url", "origin").stdout.strip()


def sync(clone, remote):
    Path(clone).mkdir(parents=True, exist_ok=True)
    if not (Path(clone) / ".git").exists():
        git(clone, "init", "-q", "-b", BRANCH)
        git(clone, "remote", "add", "origin", remote)
    git(clone, "remote", "set-url", "origin", remote)
    fetched = git(clone, "fetch", "-q", "origin", BRANCH, check=False)
    if fetched.returncode == 0:
        git(clone, "reset", "-q", "--hard", f"origin/{BRANCH}")
    elif (
        git(clone, "ls-remote", "--exit-code", "--heads", "origin", BRANCH, check=False).returncode
        != 2
    ):
        sys.exit(f"cannot read {BRANCH} from the remote: {fetched.stderr.strip()}")
    path = Path(clone) / FILE
    return path.read_text(encoding="utf-8") if path.exists() else ""


def load_skipped(path):
    try:
        return set(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def save_skipped(path, skipped):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(sorted(skipped)), encoding="utf-8")


def collect(rows_module, tokens_module, known, skipped, now):
    rows = []
    for role, pattern, marker in (
        ("lead", tokens_module.LEAD_GLOB, "You are the lead agent"),
        ("builder", tokens_module.BUILDER_GLOB, "You are the builder agent"),
    ):
        for session in tokens_module.transcript_sessions(pattern, marker):
            if rows_module.is_finished(session, now):
                rows.append(
                    rows_module.transcript_row(rows_module.session_role(role, session), session)
                )
    for role, workflow in tokens_module.CI_ROLES.items():
        for run in tokens_module.finished_runs(workflow):
            run_id = f"ci-{run['databaseId']}"
            if run_id in known or run_id in skipped:
                continue
            log = tokens_module.run_log(run["databaseId"])
            if log is None:
                continue
            facts = tokens_module.run_log_facts(log)
            if facts["turns"] is None:
                skipped.add(run_id)
                continue
            rows.append(rows_module.ci_row(role, run, facts))
    return rows


def publish(clone, remote, build_lines):
    added = 0
    for _ in range(PUSH_ATTEMPTS):
        existing = sync(clone, remote)
        lines = build_lines(existing)
        added = len(lines) or added
        if lines:
            separator = "" if not existing or existing.endswith("\n") else "\n"
            with open(Path(clone) / FILE, "a", encoding="utf-8") as f:
                f.write(separator + "\n".join(lines) + "\n")
            git(clone, "add", FILE)
            git(
                clone,
                "-c",
                "user.name=token-export",
                "-c",
                "user.email=actions@users.noreply.github.com",
                "commit",
                "-qm",
                f"tokens: {len(lines)} rows",
            )
        if not lines and git(clone, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode:
            return 0
        if git(clone, "push", "-q", "origin", BRANCH, check=False).returncode == 0:
            return added
    sys.exit("push to agent-data kept being rejected")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--remote")
    parser.add_argument("--clone", default=DEFAULT_CLONE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    rows_module, tokens_module = load("token-rows"), load("agent-tokens")
    links_module = load("pr-links")
    now = time.time()

    skipped_path = Path(args.clone) / SKIPPED_FILE
    skipped = set() if args.dry_run else load_skipped(skipped_path)

    def build_lines(existing):
        known = rows_module.known_run_ids(existing)
        collected = collect(rows_module, tokens_module, known, skipped, now)
        for repo in {row.get("repo", tokens_module.REPO) for row in collected}:
            own = [row for row in collected if row.get("repo", tokens_module.REPO) == repo]
            links_module.link(own, links_module.fetch_prs(repo))
        return rows_module.new_lines(existing, collected)

    if args.dry_run:
        sys.stdout.write("\n".join(build_lines("")) + "\n")
        return
    added = publish(args.clone, args.remote or origin_url(), build_lines)
    save_skipped(skipped_path, skipped)
    print(f"added {added} rows")


if __name__ == "__main__":
    main()
