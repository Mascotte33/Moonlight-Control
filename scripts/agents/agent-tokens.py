import glob
import json
import os
import re
import subprocess
import sys

REPO = "Mascotte33/Moonlight-Control"
LEAD_GLOB = "/mnt/c/Users/*/.claude/projects/C--Users-*-moonlight-control/*.jsonl"
BUILDER_GLOB = os.path.expanduser("~/.claude/projects/-root-mlc-builder-*/*.jsonl")
CACHE = os.path.expanduser("~/.mlc-ci-costs.json")
CI_ROLES = {"tester": "functional-test.yml", "reviewer": "review.yml"}


def session_tokens(path):
    seen, total, first_prompt = set(), 0, ""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            msg = row.get("message") or {}
            if (
                not first_prompt
                and row.get("type") == "user"
                and isinstance(msg.get("content"), str)
            ):
                first_prompt = msg["content"]
            usage = msg.get("usage")
            if not usage or msg.get("id") in seen:
                continue
            seen.add(msg.get("id"))
            total += sum(
                usage.get(k) or 0
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                )
            )
    return total, first_prompt


def transcript_role(pattern, prompt_marker):
    sessions = []
    for path in glob.glob(pattern):
        tokens, prompt = session_tokens(path)
        if tokens and prompt_marker in prompt:
            sessions.append((os.path.getmtime(path), tokens))
    sessions.sort()
    return {
        "tokens_last": sessions[-1][1] if sessions else None,
        "tokens_total": sum(t for _, t in sessions),
        "runs": len(sessions),
    }


def builder_by_issue():
    by_issue = {}
    for path in glob.glob(BUILDER_GLOB):
        issue = re.search(r"mlc-builder-(\d+)", path)
        if issue:
            tokens, _ = session_tokens(path)
            by_issue[issue[1]] = by_issue.get(issue[1], 0) + tokens
    return by_issue


def run_cost(run_id):
    log = subprocess.run(  # noqa: S603 fixed gh argv, no shell
        ["gh", "run", "view", str(run_id), "-R", REPO, "--log"],  # noqa: S607 gh resolved from PATH by design
        capture_output=True,
        text=True,
    ).stdout
    costs = [float(c) for c in re.findall(r'"total_cost_usd":\s*([0-9.]+)', log)]
    return round(max(costs), 4) if costs else 0.0


def ci_role(workflow, cache):
    out = subprocess.run(  # noqa: S603 fixed gh argv, no shell
        [  # noqa: S607 gh resolved from PATH by design
            "gh",
            "run",
            "list",
            "-R",
            REPO,
            "--workflow",
            workflow,
            "--limit",
            "100",
            "--json",
            "databaseId,conclusion",
        ],
        capture_output=True,
        text=True,
    ).stdout
    runs = [
        r["databaseId"]
        for r in json.loads(out or "[]")
        if r["conclusion"] in ("success", "failure")
    ]
    for run_id in runs:
        if str(run_id) not in cache:
            cache[str(run_id)] = run_cost(run_id)
    costs = [cache[str(r)] for r in runs if cache[str(r)]]
    return {
        "cost_last": costs[0] if costs else None,
        "cost_total": round(sum(costs), 2),
        "runs": len(costs),
    }


def main():
    try:
        with open(CACHE) as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    report = {
        "lead": transcript_role(LEAD_GLOB, "You are the lead agent"),
        "builder": transcript_role(BUILDER_GLOB, "You are the builder agent"),
    }
    report["builder_by_issue"] = builder_by_issue()
    for role, workflow in CI_ROLES.items():
        report[role] = ci_role(workflow, cache)
    with open(CACHE, "w") as f:
        json.dump(cache, f)
    json.dump(report, sys.stdout)


if __name__ == "__main__":
    main()
