from __future__ import annotations

from pathlib import Path

from mlc.observability.errors import RefusedError

REPO = Path(__file__).resolve().parents[3]
STACK = REPO / "infra" / "observability"
RENDER = REPO / "scripts" / "observability" / "render-alertmanager.py"


def require_checkout() -> None:
    missing = [str(p) for p in (STACK / "compose.yml", RENDER) if not p.exists()]
    if missing:
        raise RefusedError(f"run it from a repository checkout; missing {', '.join(missing)}")
