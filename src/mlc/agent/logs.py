from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

DEFAULT_LINES = 200
MAX_LINES = 2000
BLOCK_BYTES = 64 * 1024
MAX_TAIL_BYTES = 4 * 1024 * 1024


def log_file_from_env(environ: Mapping[str, str]) -> Path | None:
    value = environ.get("MLC_LOG_FILE", "")
    return Path(value) if value else None


def read_tail(path: Path, lines: int) -> tuple[list[str], bool, bool]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise IsADirectoryError(f"not a regular file: {path}")
        end = handle.seek(0, os.SEEK_END)
        start = end
        data = b""
        while start > 0 and data.count(b"\n") <= lines and end - start < MAX_TAIL_BYTES:
            step = min(BLOCK_BYTES, start, MAX_TAIL_BYTES - (end - start))
            start -= step
            handle.seek(start)
            data = handle.read(step) + data
    partial = bool(data) and not data.endswith(b"\n")
    parts = data.split(b"\n")
    if start > 0 and len(parts) > 1:
        parts = parts[1:]
    if parts and parts[-1] == b"":
        parts.pop()
    truncated = start > 0 and len(parts) < lines
    tail = [p.decode("utf-8", errors="replace").rstrip("\r") for p in parts[-lines:]]
    return tail, truncated, partial


def logs_router(log_file: Path | None) -> APIRouter:
    router = APIRouter()

    @router.get("/logs")
    def logs(
        lines: Annotated[int, Query(ge=1, le=MAX_LINES)] = DEFAULT_LINES,
    ) -> dict[str, Any]:
        if log_file is None:
            raise HTTPException(status_code=503, detail="log file not configured")
        try:
            tail, truncated, partial = read_tail(log_file, lines)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="log file not found") from exc
        except OSError as exc:
            raise HTTPException(status_code=503, detail="log file unreadable") from exc
        reply = {"lines": tail, "truncated": truncated}
        return reply | {"partial": True} if partial else reply

    return router
