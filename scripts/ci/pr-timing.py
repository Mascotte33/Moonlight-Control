from datetime import datetime

from verdict import verdict_lines

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def seconds(start, end):
    if not start or not end:
        return None
    try:
        delta = datetime.strptime(end, TIME_FORMAT) - datetime.strptime(start, TIME_FORMAT)
    except ValueError:
        return None
    return max(0, int(delta.total_seconds()))


def timing(info, issue, ci_runs, comments):
    ends = [r.get("updated_at") or r.get("created_at") for r in ci_runs]
    ci_end = max((e for e in ends if e), default=None)
    verdicts = [
        c["created_at"]
        for c in comments
        if c.get("created_at")
        and (
            verdict_lines("review", c.get("body") or "")
            or verdict_lines("test", c.get("body") or "")
        )
    ]
    return {
        "issue_to_merge_s": seconds(issue and issue.get("created_at"), info["merged_at"]),
        "queue_s": seconds(issue and issue.get("created_at"), info.get("created_at")),
        "ci_wait_s": sum(
            seconds(r.get("created_at"), r.get("updated_at") or r.get("created_at")) or 0
            for r in ci_runs
        ),
        "verdict_wait_s": seconds(ci_end, max(verdicts, default=None)),
    }
