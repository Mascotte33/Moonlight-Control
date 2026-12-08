import subprocess
import sys
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from mlc.agent.screenshot import screenshot_router

PNG = b"\x89PNG\r\n\x1a\nbody"


def hanging_capture():
    release = threading.Event()
    calls = []

    def capture():
        calls.append(1)
        release.wait(30)
        return PNG

    return capture, release, calls


def client(capture, timeout_s):
    app = FastAPI()
    app.include_router(screenshot_router(capture, timeout_s))
    return TestClient(app)


def test_hung_capture_times_out_with_503():
    capture, release, _ = hanging_capture()
    try:
        started = time.monotonic()
        response = client(capture, 0.2).get("/screenshot")
        assert time.monotonic() - started < 5
        assert response.status_code == 503
        assert response.json() == {"detail": "capture timed out"}
    finally:
        release.set()


def test_second_request_is_busy_while_capture_hangs_and_recovers_after():
    capture, release, calls = hanging_capture()
    app = client(capture, 0.2)
    try:
        assert app.get("/screenshot").json() == {"detail": "capture timed out"}
        for _ in range(5):
            response = app.get("/screenshot")
            assert response.status_code == 503
            assert response.json() == {"detail": "capture busy"}
        assert len(calls) == 1
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while (response := app.get("/screenshot")).status_code != 200:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert response.content == PNG
    assert len(calls) == 2


def test_hung_capture_does_not_block_agent_exit():
    script = (
        "import threading\n"
        "from fastapi import FastAPI\n"
        "from fastapi.testclient import TestClient\n"
        "from mlc.agent.screenshot import screenshot_router\n"
        "app = FastAPI()\n"
        "app.include_router(screenshot_router(lambda: threading.Event().wait(), 0.1))\n"
        "print(TestClient(app).get('/screenshot').status_code)\n"
    )
    done = subprocess.run(  # noqa: S603 - runs this interpreter on a fixed script
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=20
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "503"
