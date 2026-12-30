import os
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn

HOST = "127.0.0.1"
ATTEMPTS = 5
START_S = 30.0
TAKEN = "address already in use"
LISTEN = "0A"
TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
NO_PROOF = "cannot prove who owns the port: /proc/net/tcp is missing (Windows uses http.sys)"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


@contextmanager
def closed_port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        yield sock.getsockname()[1]


def require_owner_proof():
    if not Path(TABLES[0]).exists():
        pytest.skip(NO_PROOF)


def listening_sockets(port: int) -> set[str]:
    found = set()
    for table in TABLES:
        for row in Path(table).read_text().splitlines()[1:]:
            fields = row.split()
            if fields[3] == LISTEN and int(fields[1].rpartition(":")[2], 16) == port:
                found.add(f"socket:[{fields[9]}]")
    return found


def listens(pid: int, port: int) -> bool:
    wanted = listening_sockets(port)
    for fd in Path(f"/proc/{pid}/fd").glob("*"):
        try:
            if os.readlink(fd) in wanted:
                return True
        except FileNotFoundError:
            continue
    return False


def output(log: Path) -> str:
    return log.read_text(errors="replace") if log.exists() else ""


def owns(proc, port: int, log: Path) -> bool:
    deadline = time.monotonic() + START_S
    while proc.poll() is None:
        if listens(proc.pid, port):
            return True
        if time.monotonic() > deadline:
            raise AssertionError(f"server never listened on {port}:\n{output(log)}")
        time.sleep(0.02)
    return False


def start_on_own_port(launch, log: Path):
    for _ in range(ATTEMPTS):
        port = free_port()
        log.write_bytes(b"")
        try:
            proc = launch(port)
            try:
                owned = owns(proc, port, log)
            except BaseException:
                proc.kill()
                proc.wait(5)
                raise
            if owned:
                return proc, port
        except Exception:
            if TAKEN not in output(log).lower():
                raise
            continue
        assert TAKEN in output(log).lower(), f"server exited with {proc.returncode}:\n{output(log)}"
    raise AssertionError(f"no own port in {ATTEMPTS} attempts:\n{output(log)}")


@contextmanager
def serving(app, **options):
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=0, **options))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + START_S
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server did not start"
            time.sleep(0.02)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()
