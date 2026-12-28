from __future__ import annotations

from pathlib import Path

MIN_TOKEN_LENGTH = 32
REPO_ROOT = Path(__file__).resolve().parents[3]


class HubTokenError(ValueError):
    pass


def inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def load_hub_token(file: str | None, repo_root: Path = REPO_ROOT) -> str:
    if not file:
        raise HubTokenError("MLC_HUB_TOKEN_FILE is not set; point it at a file outside the repo")
    path = Path(file).expanduser().resolve()
    if inside(path, repo_root.resolve()):
        raise HubTokenError(
            f"MLC_HUB_TOKEN_FILE={file!r} refused: the token file must be outside the repo"
        )
    try:
        token = path.read_text().strip()
    except OSError as exc:
        raise HubTokenError(f"MLC_HUB_TOKEN_FILE={file!r} is not readable: {exc.strerror}") from exc
    if len(token) < MIN_TOKEN_LENGTH:
        raise HubTokenError(
            f"hub token is too short ({len(token)} chars); it needs at least {MIN_TOKEN_LENGTH}"
        )
    if not token.isascii() or any(c.isspace() for c in token):
        raise HubTokenError("hub token must be ASCII without spaces")
    return token
