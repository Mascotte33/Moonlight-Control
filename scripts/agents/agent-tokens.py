import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from phase import load_starts, phase_of  # noqa: E402 - sibling script, not a package

REPO = "Mascotte33/Moonlight-Control"
LEAD_GLOB = "/mnt/c/Users/*/.claude/projects/C--Users-*-moonlight-control*/*.jsonl"
LEAD_MARKER = "You are the lead agent"
LEAD_TITLES = ("[mlc:lead]", "lead:phase")
BUILDER_GLOB = os.path.expanduser("~/.claude/projects/-root-mlc-builder-*/*.jsonl")
CACHE = os.path.expanduser("~/.mlc-ci-costs.json")
CI_ROLES = {"tester": "functional-test.yml", "reviewer": "review.yml"}
SPLIT_FIELDS = {
    "input": "input_tokens",
    "output": "output_tokens",
    "cache_write": "cache_creation_input_tokens",
    "cache_read": "cache_read_input_tokens",
}
SYNTHETIC_MODEL = "<synthetic>"
USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def count(usage, field):
    value = usage.get(field)
    return value if isinstance(value, int) else 0


def session_usage(path, counted=frozenset()):
    seen, total, first_prompt, title = set(), 0, "", ""
    split = dict.fromkeys(SPLIT_FIELDS, 0)
    model, ended, messages = None, None, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            if row.get("type") == "custom-title":
                title = str(row.get("customTitle") or "") or title
            msg = row.get("message")
            if not isinstance(msg, dict):
                continue
            if (
                not first_prompt
                and row.get("type") == "user"
                and isinstance(msg.get("content"), str)
            ):
                first_prompt = msg["content"]
            usage = msg.get("usage")
            if not isinstance(usage, dict) or msg.get("id") in seen or msg.get("id") in counted:
                continue
            seen.add(msg.get("id"))
            if msg.get("model") != SYNTHETIC_MODEL:
                model = msg.get("model") or model
            ended = row.get("timestamp") or ended
            for key, field in SPLIT_FIELDS.items():
                split[key] += count(usage, field)
            tokens = sum(count(usage, k) for k in USAGE_KEYS)
            total += tokens
            messages.append((row.get("timestamp"), tokens))
    return {
        "session_id": os.path.splitext(os.path.basename(path))[0],
        "prompt": first_prompt,
        "title": title,
        "ids": seen - {None},
        "messages": messages,
        "tokens": total,
        "cache_read_tokens": split["cache_read"],
        "split": split,
        "turns": len(seen),
        "model": model,
        "ended": ended,
        "mtime": os.path.getmtime(path),
    }


def has_role(info, prompt_marker):
    if prompt_marker in info["prompt"]:
        return True
    return prompt_marker == LEAD_MARKER and any(
        text.startswith(LEAD_TITLES) for text in (info["title"], info["prompt"])
    )


def modified(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def transcript_sessions(pattern, prompt_marker):
    sessions, counted = [], set()
    for path in sorted(glob.glob(pattern), key=modified):
        try:
            info = session_usage(path, counted)
        except OSError:
            continue
        if info["tokens"] and has_role(info, prompt_marker):
            counted |= info["ids"]
            sessions.append(info)
    return sessions


def phase_totals(sessions, later=()):
    totals = {}
    for session in sessions:
        own = {}
        for stamp, tokens in session["messages"]:
            phase = str(phase_of(stamp, later)) if isinstance(stamp, str) else "unknown"
            own[phase] = own.get(phase, 0) + tokens
        for phase, tokens in own.items():
            total = totals.setdefault(phase, {"tokens": 0, "sessions": 0})
            total["tokens"] += tokens
            total["sessions"] += 1
    return totals


def transcript_role(pattern, prompt_marker, later=()):
    sessions = transcript_sessions(pattern, prompt_marker)
    return {
        "tokens_last": sessions[-1]["tokens"] if sessions else None,
        "tokens_total": sum(s["tokens"] for s in sessions),
        "runs": len(sessions),
        "by_phase": phase_totals(sessions, later),
    }


def builder_by_issue():
    by_issue = {}
    for path in glob.glob(BUILDER_GLOB):
        issue = re.search(r"mlc-builder-(ml)?(\d+)", path)
        if issue:
            key = f"Moonlight#{issue[2]}" if issue[1] else issue[2]
            by_issue[key] = by_issue.get(key, 0) + session_usage(path)["tokens"]
    return by_issue


def run_log(run_id):
    done = subprocess.run(  # noqa: S603 fixed gh argv, no shell
        ["gh", "run", "view", str(run_id), "-R", REPO, "--log"],  # noqa: S607 gh resolved from PATH by design
        capture_output=True,
        text=True,
    )
    return done.stdout if done.returncode == 0 else None


def run_log_facts(log):
    def first(pattern, cast):
        found = re.search(pattern, log)
        return cast(found.group(1)) if found else None

    return {
        "model": first(r'"model": "([^"]+)"', str),
        "turns": first(r'"num_turns":\s*(\d+)', int),
        "effort": first(r"--effort (\w+)", str),
        "pr": first(r"\bPR: (\d+)", int),
        "cost_usd": run_cost_from_log(log),
    }


def run_cost_from_log(log):
    costs = [float(c) for c in re.findall(r'"total_cost_usd":\s*([0-9.]+)', log)]
    return round(max(costs), 4) if costs else None


def run_cost(run_id):
    return run_cost_from_log(run_log(run_id) or "") or 0.0


def finished_runs(workflow):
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
            "databaseId,conclusion,createdAt",
        ],
        capture_output=True,
        text=True,
    ).stdout
    return [r for r in json.loads(out or "[]") if r["conclusion"] in ("success", "failure")]


def ci_role(workflow, cache):
    runs = [r["databaseId"] for r in finished_runs(workflow)]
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
    later = load_starts()
    report = {
        "lead": transcript_role(LEAD_GLOB, LEAD_MARKER, later),
        "builder": transcript_role(BUILDER_GLOB, "You are the builder agent", later),
    }
    report["builder_by_issue"] = builder_by_issue()
    for role, workflow in CI_ROLES.items():
        report[role] = ci_role(workflow, cache)
    with open(CACHE, "w") as f:
        json.dump(cache, f)
    json.dump(report, sys.stdout)


if __name__ == "__main__":
    main()
