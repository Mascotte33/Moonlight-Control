from __future__ import annotations

from collections.abc import Mapping

from mlc.observability.errors import RefusedError


def refuse_live_env(env: Mapping[str, str]) -> None:
    value = env.get("MLC_LIVE_MODE", "false")
    if value != "false":
        raise RefusedError(f"MLC_LIVE_MODE must be 'false', got {value!r}")


def refuse_live_bot(state: dict) -> None:
    live = ((state.get("snapshot") or {}).get("bot") or {}).get("live_mode")
    if live is not False:
        raise RefusedError(f"bot must report live_mode false, got {live!r}")
