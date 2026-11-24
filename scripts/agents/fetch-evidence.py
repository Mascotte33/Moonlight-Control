import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ALLOWED_MEMBER = re.compile(r"^\w[\w.-]*/\w[\w.-]*\.(json|png)$")
MAX_MEMBER_BYTES = 5_000_000


def gh(*args: str) -> bytes:
    return subprocess.run(  # noqa: S603
        ["gh", *args],  # noqa: S607
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=120,
    ).stdout


def recent_prs(limit: int = 30) -> list[int]:
    out = gh("pr", "list", "--state", "all", "--limit", str(limit), "--json", "number")
    return [pr["number"] for pr in json.loads(out)]


def newest_artifact(pr: int) -> dict | None:
    out = gh(
        "api",
        f"repos/{{owner}}/{{repo}}/actions/artifacts?name=verify-evidence-pr-{pr}&per_page=100",
    )
    live = [a for a in json.loads(out)["artifacts"] if not a["expired"]]
    return max(live, key=lambda a: a["created_at"], default=None)


def extract(archive: bytes, target: Path) -> None:
    target.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        for info in zf.infolist():
            if info.is_dir() or not ALLOWED_MEMBER.match(info.filename):
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                continue
            dest = target / info.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))


def cached_id(target: Path) -> int | None:
    try:
        return json.loads((target / "artifact.json").read_text())["id"]
    except (OSError, ValueError, KeyError):
        return None


def fetch_pr(pr: int, cache: Path) -> None:
    artifact = newest_artifact(pr)
    target = cache / f"pr-{pr}"
    if artifact is None or cached_id(target) == artifact["id"]:
        return
    archive = gh("api", f"repos/{{owner}}/{{repo}}/actions/artifacts/{artifact['id']}/zip")
    fresh = cache / f".pr-{pr}.new"
    extract(archive, fresh)
    meta = {"id": artifact["id"], "created_at": artifact["created_at"], "pr": pr}
    (fresh / "artifact.json").write_text(json.dumps(meta))
    if target.exists():
        for old in sorted(target.rglob("*"), reverse=True):
            old.rmdir() if old.is_dir() else old.unlink()
        target.rmdir()
    fresh.rename(target)


def main(argv: list[str]) -> int:
    cache = Path(argv[1])
    cache.mkdir(parents=True, exist_ok=True)
    prs = [int(a) for a in argv[2:]] or recent_prs()
    for pr in prs:
        try:
            fetch_pr(pr, cache)
        except (
            subprocess.SubprocessError,
            OSError,
            ValueError,
            KeyError,
            zipfile.BadZipFile,
        ) as exc:
            print(f"pr {pr}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
