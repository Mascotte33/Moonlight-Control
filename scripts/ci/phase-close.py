import argparse
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase import (  # noqa: E402 - sibling script, not a package
    PHASE_STARTS,
    derived_starts,
    milestone_phases,
    phase_of,
)

LESSON_PRS = re.compile(r"\(PRs? #[^)]*\)")


def read_rows(text):
    path = Path(__file__).with_name("phase-report.py")
    spec = importlib.util.spec_from_file_location("phase_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.read_rows(text)


def redact(text):
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(name):
            text = text.replace(os.environ[name], "***")
    return text


def gh(*args):
    try:
        done = subprocess.run(  # noqa: S603 - fixed gh argv
            ["gh", *args],  # noqa: S607 - gh from PATH
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.CalledProcessError as error:
        print(f"gh {' '.join(args[:2])} failed: {redact(error.stderr.strip())}", file=sys.stderr)
        raise
    return done.stdout


def fetch(path):
    pages = json.loads(gh("api", "--paginate", "--slurp", path))
    return [item for page in pages for item in page]


def references(pr, repo):
    text = f"{pr.get('title') or ''}\n{pr.get('body') or ''}"
    name = re.escape(repo)
    pattern = rf"(?:(?<![\w/-])#|(?<![\w-]){name}(?:#|/(?:issues|pull)/))(\d+)"
    found = {int(n) for n in re.findall(pattern, text, re.I)}
    branch = re.search(r"issue-(\d+)", (pr.get("head") or {}).get("ref") or "")
    if branch:
        found.add(int(branch[1]))
    return found


def is_done(members, open_prs, repo):
    broken = [i for i in members if i.get("state") is None or i.get("number") is None]
    for item in broken:
        print(
            f"Skipped milestone member without state or number, so not done: "
            f"number={item.get('number')} title={item.get('title')!r}",
            file=sys.stderr,
        )
    if broken or any(item["state"] == "open" for item in members):
        return False
    issues = {item["number"] for item in members if "pull_request" not in item}
    return not any(references(pr, repo) & issues for pr in open_prs)


def unfiled(number, items, starts):
    start = starts.get(number) or max(day for n, day in starts.items() if n < number)
    return [
        i["number"]
        for i in items
        if i.get("state") == "open"
        and "pull_request" not in i
        and not i.get("milestone")
        and (i.get("created_at") or "") >= start
    ]


def exists(number, items):
    title = re.compile(rf"Phase {number} close-out\b", re.I)
    return any("pull_request" not in i and title.match(i["title"]) for i in items)


def lesson_prs(lessons):
    done = set()
    for line in lessons.splitlines():
        if line.startswith("## ") and "Moonlight repo" not in line:
            for group in LESSON_PRS.findall(line):
                done.update(int(n) for n in re.findall(r"#(\d+)", group))
    return done


def merged_prs(number, members, items, repo):
    issues = {i["number"] for i in members if "pull_request" not in i}
    own = {i["number"] for i in members if "pull_request" in i}
    return {
        i["number"]
        for i in items
        if (i.get("pull_request") or {}).get("merged_at")
        and i.get("number") is not None
        and (i["number"] in own or references(i, repo) & issues)
    }


def merged_in(row, number, later):
    stamp = row.get("merged_at")
    return isinstance(stamp, str) and phase_of(stamp, later) == number


def retros(number, members, rows, lessons, later):
    numbers = {item["number"] for item in members}
    wanted = {
        row["pr"]
        for row in rows
        if row.get("needs_retro") is True
        and isinstance(row.get("pr"), int)
        and (merged_in(row, number, later) or {row["pr"], row.get("issue")} & numbers)
    }
    return sorted(wanted - lesson_prs(lessons))


def listed(numbers):
    return ", ".join(f"#{n}" for n in numbers) if numbers else "none"


def readme_criterion(number):
    return (
        f"- [ ] README.md is up to date before Phase {number + 1} starts: a Phase {number} section "
        "(delivered,\n  quality, cost, what we learned) and the status table and line."
    )


def readme_has_section(number, readme):
    return re.search(rf"^### Phase {number}\b", readme, re.M) is not None


def body(number, retro, unmeasured):
    retro_list = listed(retro)
    missing = (
        f"\n  Merged PRs with no metrics row yet, check them too: {listed(unmeasured)}."
        if unmeasured
        else ""
    )
    return f"""Phase {number} has no open issue or PR left. Close it out.

## Acceptance criteria
- [ ] A retro for each `needs_retro` PR without a lesson in docs/lessons.md: {retro_list}.{missing}
- [ ] The Phase {number} label is in `scripts/ci/phase.py`, with a test.
- [ ] The report is regenerated with `scripts/ci/phase-report.py`.
{readme_criterion(number)}
- [ ] The process changes log in `docs/plan.md` has the Phase {number} rows.
- [ ] A `Phase {number} review` issue exists (Lead step 6a).

## Files
- docs/lessons.md
- scripts/ci/phase.py
- scripts/ci/phase-report.py
- README.md
- docs/plan.md
- tests/test_phase_metrics.py
"""


def automated_body(number, retro, unmeasured):
    missing = (
        f"\n  Merged PRs with no metrics row yet, not in the report: {listed(unmeasured)}."
        if unmeasured
        else ""
    )
    return f"""Phase {number} has no open issue or PR left.
A script opens the report PR, so no builder is needed.

## Acceptance criteria
- [ ] The generated report PR is merged (its test run covers the generators).
- [ ] A retro for each `needs_retro` PR without a lesson in docs/lessons.md:
  {listed(retro)}.{missing}
{readme_criterion(number)}
- [ ] A `Phase {number} review` issue exists (Lead step 6a).

## Files
- README.md
- docs/experiment.json
- docs/report/quality.svg
- docs/report/cost.svg
"""


def create_issue(repo, number, text, labels):
    args = ["issue", "create", "--repo", repo, "--title", f"Phase {number} close-out"]
    return gh(*args, *labels, "--body", text).strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("metrics")
    parser.add_argument("--lessons", default="docs/lessons.md")
    parser.add_argument("--readme", default="README.md")
    parser.add_argument("--root")
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    rows = read_rows(Path(args.metrics).read_text(encoding="utf-8"))
    lessons = Path(args.lessons).read_text(encoding="utf-8")
    readme = Path(args.readme).read_text(encoding="utf-8")
    items = fetch(f"repos/{repo}/issues?state=all&per_page=100")
    open_prs = fetch(f"repos/{repo}/pulls?state=open&per_page=100")
    found = milestone_phases(items)
    phase_pr = importlib.import_module("phase-pr")
    later = derived_starts(found)
    starts = dict(PHASE_STARTS) | dict(later)
    for number, members in found.items():
        if exists(number, items) or not is_done(members, open_prs, repo):
            continue
        held = unfiled(number, items, starts)
        if held:
            print(
                f"Phase {number} close-out held by open issues without a milestone: {listed(held)}",
                file=sys.stderr,
            )
            continue
        measured = {row.get("pr") for row in rows}
        unmeasured = sorted(merged_prs(number, members, items, repo) - measured)
        retro = retros(number, members, rows, lessons, later)
        manual = body(number, retro, unmeasured)
        if not args.root:
            print(create_issue(repo, number, manual, ["--label", "agent-ready"]))
            continue
        url = create_issue(repo, number, automated_body(number, retro, unmeasured), [])
        print(url)
        issue = int(url.rsplit("/", 1)[1])
        closes = not retro and not unmeasured and readme_has_section(number, readme)
        try:
            print(phase_pr.open_pr(args.root, repo, number, issue, found, rows, closes, gh))
        except Exception as error:
            kept = getattr(error, "kept_branch", None)
            text = f"{kept}\n{manual}" if kept else manual
            gh("issue", "edit", url, "--add-label", "agent-ready", "--body", text)
            raise


if __name__ == "__main__":
    main()
