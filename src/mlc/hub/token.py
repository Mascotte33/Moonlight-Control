from __future__ import annotations

from pathlib import Path

MIN_TOKEN_LENGTH = 32
REPO_ROOT = Path(__file__).resolve().parents[3]


class HubTokenError(ValueError):
    pass


def inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def outside_repo(name: str, file: str | None, what: str, repo_root: Path = REPO_ROOT) -> Path:
    if not file:
        raise HubTokenError(f"{name} is not set; point it at a file outside the repo")
    path = Path(file).expanduser().resolve()
    if inside(path, repo_root.resolve()):
        raise HubTokenError(f"{name}={file!r} refused: the {what} file must be outside the repo")
    return path


def load_hub_token(
    file: str | None,
    repo_root: Path = REPO_ROOT,
    *,
    name: str = "MLC_HUB_TOKEN_FILE",
    what: str = "hub token",
) -> str:
    path = outside_repo(name, file, "token", repo_root)
    try:
        token = path.read_text().strip()
    except (OSError, UnicodeDecodeError) as exc:
        reason = getattr(exc, "strerror", None) or "not text"
        raise HubTokenError(f"{name}={file!r} is not readable: {reason}") from exc
    if len(token) < MIN_TOKEN_LENGTH:
        raise HubTokenError(
            f"{what} is too short ({len(token)} chars); it needs at least {MIN_TOKEN_LENGTH}"
        )
    if not token.isascii() or any(c.isspace() for c in token):
        raise HubTokenError(f"{what} must be ASCII without spaces")
    return token
