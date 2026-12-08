from __future__ import annotations

import sys
import threading
from pathlib import Path

from mlc.agent.app import create_app, serve


def hang() -> bytes:
    threading.Event().wait()
    return b""


def build(ipc_root: Path, token: str):
    return create_app(
        ipc_root / "state.fifo",
        token=token,
        command_endpoint=f"ipc://{ipc_root}/command",
        log_file=ipc_root / "log.fifo",
        screenshot_capture=hang,
    )


if __name__ == "__main__":
    root, token, port = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    serve(build(root, token), "127.0.0.1", port)
