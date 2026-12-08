import shutil
import tempfile
from pathlib import Path

import pytest
from postman_helpers import build_stack


@pytest.fixture
def ipc_root():
    root = Path(tempfile.mkdtemp(prefix="mlc", dir="/tmp"))  # noqa: S108 - AF_UNIX socket paths are limited to 107 bytes
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def stack(tmp_path):
    return build_stack(tmp_path)
