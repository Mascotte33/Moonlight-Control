import os
import shutil
import tempfile
import zlib
from pathlib import Path

import pytest
from postman_helpers import build_stack


def pytest_collection_modifyitems(items):
    shard = os.environ.get("MLC_TEST_SHARD")
    if shard:
        index, count = map(int, shard.split("/"))
        items[:] = [i for i in items if zlib.crc32(i.nodeid.encode()) % count == index - 1]


@pytest.fixture(scope="session")
def empty_phase_starts(tmp_path_factory):
    path = tmp_path_factory.mktemp("phase") / "phase-starts.json"
    path.write_text("[]", encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def offline_phase_starts(monkeypatch, empty_phase_starts):
    monkeypatch.setenv("MLC_PHASE_STARTS", str(empty_phase_starts))


@pytest.fixture
def ipc_root():
    root = Path(tempfile.mkdtemp(prefix="mlc", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def stack(tmp_path):
    return build_stack(tmp_path)
