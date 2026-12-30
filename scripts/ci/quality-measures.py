import argparse
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase import load_starts, phase_of  # noqa: E402 - sibling script, not a package

UNKNOWN = "unknown"
INFRA_REFS = ("wsl", "usage", "gh", "postman")
LESSON = re.compile(r"^## (\d{4}-\d{2}-\d{2}) — (.+?)(?: \(PR #(\d+)\))?$")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


finding_class = load("finding-class")
post_merge = load("post-merge")


def read_rows(text):
    rows = []
    for line in (text or "").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def valid_day(value):
    try:
        date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return False
    return isinstance(value, str) and len(value) >= 10


def merged_rows(rows):
    return [r for r in rows if valid_day(r.get("merged_at"))]


def keys(day, later=()):
    return {"phase": phase_of(day, later), "day": day[:10]}


def read_lessons(text):
    lessons = []
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        found = LESSON.match(line)
        if not found:
            continue
        body = " ".join(lines[i + 1 : i + 4])
        kind = finding_class.classify(found.group(2) + " " + body)
        lessons.append({"date": found.group(1), "title": found.group(2), "type": kind})
    return lessons


def read_events(directory):
    if directory is None:
        return None
    events = []
    for path in sorted(Path(directory).rglob("*.msg")):
        text = path.read_text(encoding="utf-8", errors="replace")
        parts = [p.strip() for p in text.split("|")]
        stamp = path.name[:8]
        if len(parts) < 3 or not stamp.isdigit():
            continue
        day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
        events.append({"day": day, "ref": parts[1], "result": parts[2]})
    return events


def is_infra(event):
    return event["result"] == "INFRA" or event["ref"] in INFRA_REFS


def count_of(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def interventions(rows, direct, by, later=()):
    if direct is None and all(count_of(r.get("human_comments")) is None for r in rows):
        return None
    out = {}
    for row in rows:
        bucket = out.setdefault(keys(row["merged_at"], later)[by], {})
        count = count_of(row.get("human_comments"))
        if count is None:
            bucket[UNKNOWN] = bucket.get(UNKNOWN, 0) + 1
        elif count:
            bucket["pr-comment"] = bucket.get("pr-comment", 0) + count
    for change in direct or []:
        day = change.get("date")
        if not valid_day(day):
            continue
        reason = change.get("reason") or change.get("kind") or change.get("by") or "unspecified"
        bucket = out.setdefault(keys(day, later)[by], {})
        bucket[reason] = bucket.get(reason, 0) + 1
    return out


def infra_failures(events, by, later=()):
    if events is None:
        return None
    out = {}
    for event in events:
        if is_infra(event):
            name = keys(event["day"], later)[by]
            out[name] = out.get(name, 0) + 1
    return out


def types_of(row):
    counts = row.get("finding_types")
    if counts is None and row.get("blocking_findings") == 0:
        return {}
    if isinstance(counts, dict) and all(count_of(n) is not None for n in counts.values()):
        return counts
    return None


def finding_types(rows, by, later=()):
    out = {}
    for row in rows:
        counts = types_of(row)
        bucket = out.setdefault(keys(row["merged_at"], later)[by], {})
        if counts is None:
            bucket[UNKNOWN] = bucket.get(UNKNOWN, 0) + 1
            continue
        for kind, n in counts.items():
            bucket[kind] = bucket.get(kind, 0) + n
    return out


def lesson_repeats(rows, lessons, by, later=()):
    out = {}
    for row in rows:
        counts = types_of(row)
        name = keys(row["merged_at"], later)[by]
        bucket = out.setdefault(name, {"repeats": 0})
        if counts is None:
            bucket[UNKNOWN] = bucket.get(UNKNOWN, 0) + 1
            continue
        day = row["merged_at"][:10]
        known = {x["type"] for x in lessons if x["date"] < day and x["type"] != "other"}
        bucket["repeats"] += sum(n for kind, n in counts.items() if kind in known)
    return out


def lesson_table(rows, lessons):
    table = []
    for lesson in lessons:
        later = [r for r in rows if r["merged_at"][:10] > lesson["date"]]
        known = [r for r in later if types_of(r) is not None]
        if lesson["type"] == finding_class.OTHER or not known:
            table.append({**lesson, "repeats": UNKNOWN})
            continue
        count = sum(types_of(r).get(lesson["type"], 0) for r in known)
        missing = len(later) - len(known)
        note = f"{count} (unknown for {missing} PRs)" if missing else count
        table.append({**lesson, "repeats": note})
    return table


def post_merge_fixes(rows, by, later=()):
    hit = post_merge.needing_followup(rows)
    out = {}
    for row in rows:
        name = keys(row["merged_at"], later)[by]
        out[name] = out.get(name, 0) + (row.get("pr") in hit)
    return out


def fmt(value):
    if isinstance(value, dict):
        return ", ".join(f"{k} {v}" for k, v in sorted(value.items())) or "none"
    return str(value)


def cell(source, name, empty=0):
    if source is None:
        return UNKNOWN
    return fmt(source.get(name, empty))


def measures(rows, lessons, direct, events, by, later=()):
    rows = merged_rows(rows)
    human = interventions(rows, direct, by, later)
    infra = infra_failures(events, by, later)
    types = finding_types(rows, by, later)
    repeats = lesson_repeats(rows, lessons, by, later)
    fixes = post_merge_fixes(rows, by, later)
    names = set(types) | set(human or {}) | set(infra or {})
    out = []
    for name in sorted(names):
        out.append(
            {
                "group": name,
                "human_interventions": cell(human, name),
                "finding_types": cell(types, name, UNKNOWN),
                "infra_failures": cell(infra, name),
                "lesson_repeats": cell(repeats, name, UNKNOWN),
                "post_merge_fixes": cell(fixes, name, UNKNOWN),
            }
        )
    return out


def render(title, table):
    head = (
        "human interventions | finding types | infra failures | lesson repeats | post-merge fixes"
    )
    lines = [f"{title} | {head}"]
    for r in table:
        lines.append(
            f"{r['group']} | {r['human_interventions']} | {r['finding_types']}"
            f" | {r['infra_failures']} | {r['lesson_repeats']} | {r['post_merge_fixes']}"
        )
    return "\n".join(lines)


def render_lessons(table):
    lines = ["lesson | type | repeats after"]
    lines.extend(f"{x['date']} {x['title']} | {x['type']} | {x['repeats']}" for x in table)
    return "\n".join(lines)


def read_optional(path):
    return Path(path).read_text(encoding="utf-8") if path else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("metrics")
    parser.add_argument("--lessons", default=str(HERE.parents[1] / "docs" / "lessons.md"))
    parser.add_argument("--direct")
    parser.add_argument("--inbox")
    args = parser.parse_args()
    rows = read_rows(Path(args.metrics).read_text(encoding="utf-8"))
    lessons = read_lessons(read_optional(args.lessons))
    direct_text = read_optional(args.direct)
    direct = read_rows(direct_text) if direct_text is not None else None
    events = read_events(args.inbox)
    later = load_starts()
    for by in ("phase", "day"):
        print(render(by, measures(rows, lessons, direct, events, by, later)))
        print()
    print(render_lessons(lesson_table(merged_rows(rows), lessons)))


if __name__ == "__main__":
    main()
