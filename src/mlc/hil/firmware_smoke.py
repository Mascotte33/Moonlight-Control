from __future__ import annotations

from collections.abc import Callable

SAFE_LINES = frozenset({"P", "X", "Q"})
SMOKE_STEPS: tuple[tuple[str, str], ...] = (("X", "OK"), ("P", "PONG"), ("Q", "ERR"), ("X", "OK"))


class UnsafeLineError(ValueError):
    pass


def _step(exchange: Callable[[str], str], line: str, expected: str) -> dict:
    try:
        reply = exchange(line)
    except Exception as exc:  # noqa: BLE001 - any transport failure becomes a failed step in the evidence
        reply = f"error: {exc}"
    return {"sent": line, "reply": reply, "expected": expected, "ok": reply == expected}


def run_firmware_smoke(
    exchange: Callable[[str], str], steps: tuple[tuple[str, str], ...] = SMOKE_STEPS
) -> list[dict]:
    for line, _ in steps:
        if line not in SAFE_LINES:
            raise UnsafeLineError(
                f"{line!r} is not allowed in the HIL smoke: it could send game input"
            )
    transcript: list[dict] = []
    finished = False
    try:
        for line, expected in steps:
            transcript.append(_step(exchange, line, expected))
            if not transcript[-1]["ok"]:
                break
        finished = True
    finally:
        released = bool(transcript) and transcript[-1]["sent"] == "X" and transcript[-1]["ok"]
        if not (finished and released):
            transcript.append(_step(exchange, "X", "OK"))
    return transcript
