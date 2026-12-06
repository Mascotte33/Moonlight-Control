import re
from datetime import date

FIX_TITLE = re.compile(r"\b(fix|revert|regression|hotfix)\b", re.IGNORECASE)
WINDOW_DAYS = 7


def _day(row):
    return date.fromisoformat(row["merged_at"][:10])


def needing_followup(rows):
    merged = {r["pr"]: r for r in rows if r.get("merged_at") and "pr" in r}
    hit = set()
    for later in merged.values():
        title = later.get("title") or ""
        if not FIX_TITLE.search(title):
            continue
        for ref in re.findall(r"#(\d+)", title):
            earlier = merged.get(int(ref))
            if not earlier or earlier is later:
                continue
            gap = (_day(later) - _day(earlier)).days
            if 0 <= gap <= WINDOW_DAYS:
                hit.add(earlier["pr"])
    return hit
