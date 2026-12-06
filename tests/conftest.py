import pytest
from postman_helpers import build_stack


@pytest.fixture
def stack(tmp_path):
    return build_stack(tmp_path)
