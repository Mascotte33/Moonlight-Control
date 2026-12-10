from __future__ import annotations

import sys
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.assets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(values["id"])
        asset = values.get("src") if tag == "script" else None
        if tag == "link":
            asset = values.get("href")
        if asset:
            self.assets.append(asset)


def _fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310 - agent URL from the operator, no secret sent
        return resp.read().decode()


def dashboard_problems(agent: str) -> list[str]:
    url = f"{agent.rstrip('/')}/dashboard/"
    page = _Page()
    try:
        page.feed(_fetch(url))
    except (OSError, ValueError) as exc:
        return [f"{url}: {exc}"]
    problems = [] if "estop" in page.ids else [f"{url}: no E-STOP button"]
    if not any(a.endswith(".js") for a in page.assets):
        problems.append(f"{url}: no script")
    for asset in page.assets:
        target = urljoin(url, asset)
        try:
            if not _fetch(target):
                problems.append(f"{target}: empty")
        except (OSError, ValueError) as exc:
            problems.append(f"{target}: {exc}")
    return problems


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit("usage: python -m mlc.hil.dashboard_check <agent-url>")
    problems = dashboard_problems(args[0])
    for p in problems:
        print(f"FAIL {p}")
    if not problems:
        print("PASS dashboard served with its E-STOP button and assets")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":  # pragma: no cover
    main()
