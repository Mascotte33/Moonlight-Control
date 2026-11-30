import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "ci"))
from verdict import verdict_lines  # noqa: E402 - verdict.py lives in scripts/ci, not a package

FEATURES = "verify/features"
SUMMARY_LIMIT = 160
TIMELINE_LIMIT = 30


def gh_json(*args: str) -> list:
    out = subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout
    return json.loads(out)


def load_prs() -> tuple[list, list]:
    fields = "number,title,url,files,mergedAt,comments"
    opened = gh_json("pr", "list", "--state", "open", "--limit", "50", "--json", fields)
    merged = gh_json("pr", "list", "--state", "merged", "--limit", "100", "--json", fields)
    return opened, merged


def read_feature(path: Path) -> dict:
    text = path.read_text()
    heading = re.search(r"^# (.+)$", text, re.M)
    section = re.search(r"## Sub-features\n(.*?)(?=\n## )", text, re.S)
    subs = re.findall(r"^- `([\w-]+)`", section.group(1), re.M) if section else []
    return {"slug": path.stem, "title": heading.group(1) if heading else path.stem, "subs": subs}


def index_slugs(features_dir: Path) -> list[str]:
    readme = features_dir / "README.md"
    if not readme.exists():
        return []
    return re.findall(r"\]\(\./([\w-]+)\.md\)", readme.read_text())


def touched(prs: list, slug: str) -> list:
    path = f"{FEATURES}/{slug}.md"
    return [pr for pr in prs if any(f["path"] == path for f in pr.get("files") or [])]


def pr_ref(pr: dict | None) -> dict | None:
    return {"number": pr["number"], "url": pr["url"]} if pr else None


def latest_merged(prs: list) -> dict | None:
    return max(prs, key=lambda pr: pr.get("mergedAt") or "", default=None)


def brief(value, limit: int = SUMMARY_LIMIT) -> str:
    text = value if isinstance(value, str) else json.dumps(value, separators=(",", ": "))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def summarize_evidence(data) -> dict:
    if isinstance(data, list):
        steps = [f"{s.get('sent')} -> {s.get('reply')}" for s in data if isinstance(s, dict)]
        return {"request": brief(steps[0]) if steps else "", "response": brief("; ".join(steps))}
    if not isinstance(data, dict):
        return {"request": "", "response": brief(data)}
    reply = data.get("response", data.get("reply", ""))
    return {"request": brief(data.get("request", "")), "response": brief(reply)}


def evidence_files(cache: Path) -> list[dict]:
    files = []
    for artifact in sorted(cache.glob("pr-*/artifact.json")):
        try:
            meta = json.loads(artifact.read_text())
        except (OSError, ValueError):
            continue
        root = artifact.parent
        for path in root.glob("*/*"):
            if path.suffix in (".json", ".png"):
                files.append(
                    {
                        "pr": meta.get("pr"),
                        "created_at": meta.get("created_at", ""),
                        "run": path.parent.name,
                        "name": path.stem,
                        "kind": path.suffix[1:],
                        "path": path,
                        "url": f"evidence/{root.name}/{path.parent.name}/{path.name}",
                    }
                )
    return sorted(files, key=lambda f: (f["created_at"], f["run"]), reverse=True)


def belongs(name: str, feature: dict) -> bool:
    return (
        name in feature["subs"] or name == feature["slug"] or name.startswith(feature["slug"] + "-")
    )


def evidence_for(feature: dict, files: list[dict]) -> dict:
    items, shots, seen = [], [], set()
    for f in files:
        if not belongs(f["name"], feature):
            continue
        key = (f["kind"], f["name"])
        if key in seen:
            continue
        seen.add(key)
        if f["kind"] == "png":
            shots.append({"name": f["name"], "url": f["url"], "pr": f["pr"]})
            continue
        try:
            data = json.loads(f["path"].read_text())
        except (OSError, ValueError):
            continue
        items.append(
            {"name": f["name"], "pr": f["pr"], "at": f["created_at"], **summarize_evidence(data)}
        )
    return {"items": items, "screenshots": shots}


def feature_rows(features_dir: Path, opened: list, merged: list, files: list[dict]) -> list[dict]:
    on_disk = {
        p.stem: read_feature(p) for p in sorted(features_dir.glob("*.md")) if p.stem != "README"
    }
    slugs = list(on_disk)
    for slug in index_slugs(features_dir):
        if slug not in slugs:
            slugs.append(slug)
    for pr in opened:
        for f in pr.get("files") or []:
            match = re.fullmatch(rf"{FEATURES}/([\w-]+)\.md", f["path"])
            if match and match[1] != "README" and match[1] not in slugs:
                slugs.append(match[1])
    rows = []
    for slug in slugs:
        feature = on_disk.get(slug) or {
            "slug": slug,
            "title": slug.replace("-", " ").title(),
            "subs": [],
        }
        open_hit = touched(opened, slug)
        if open_hit:
            status, pr = "in progress", open_hit[0]
        elif slug in on_disk:
            status, pr = "done", latest_merged(touched(merged, slug))
        else:
            status, pr = "missing", None
        rows.append(
            {
                "slug": slug,
                "title": feature["title"],
                "status": status,
                "pr": pr_ref(pr),
                "evidence": evidence_for(feature, files),
            }
        )
    return rows


def tester_verdict(pr: dict) -> str:
    found = [v for c in pr.get("comments") or [] for v in verdict_lines("test", c.get("body"))]
    last = found[-1] if found else ""
    return last if last in ("PASS", "FAIL") else "SKIPPED"


def timeline(merged: list) -> list[dict]:
    ordered = sorted(merged, key=lambda pr: pr.get("mergedAt") or "", reverse=True)
    return [
        {
            "number": pr["number"],
            "title": pr["title"],
            "url": pr["url"],
            "merged_at": pr.get("mergedAt") or "",
            "verdict": tester_verdict(pr),
        }
        for pr in ordered[:TIMELINE_LIMIT]
    ]


def build(features_dir: Path, opened: list, merged: list, cache: Path) -> dict:
    files = evidence_files(cache) if cache.is_dir() else []
    return {
        "features": feature_rows(features_dir, opened, merged, files),
        "timeline": timeline(merged),
    }


def main(argv: list[str]) -> int:
    cache = Path(argv[1]) if len(argv) > 1 else Path("/nonexistent")
    try:
        opened, merged = load_prs()
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        print(f"gh unavailable: {exc}", file=sys.stderr)
        opened, merged = [], []
    print(json.dumps(build(REPO / FEATURES, opened, merged, cache), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
