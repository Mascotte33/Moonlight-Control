import re

WORKFLOWS = ("Independent review", "Functional testing agent")
SHA = re.compile(r"\b[0-9a-f]{40}\b")


def pr_shas(info: dict, runs: list, commits: list | None) -> set:
    shas = {(info.get("head") or {}).get("sha")}
    shas |= {r.get("head_sha") for r in runs if r.get("name") == "CI"}
    shas |= {c.get("sha") for c in commits or [] if isinstance(c, dict)}
    return shas - {None}


def belongs(run: dict, shas: set) -> bool:
    if run.get("event") != "workflow_run":
        return True
    if run.get("conclusion") == "skipped":
        return False
    named = SHA.findall(run.get("display_title") or "")
    return bool(shas & {run.get("head_sha"), *named})


def count(info: dict, runs: list, commits: list | None) -> int:
    shas = pr_shas(info, runs, commits)
    return sum(str(r.get("name")).startswith(WORKFLOWS) and belongs(r, shas) for r in runs)
