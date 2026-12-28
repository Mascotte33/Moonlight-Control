import pytest

from mlc.hub.bind import HubBindError, hub_bind_host


def test_loopback_is_allowed():
    assert hub_bind_host(" 127.0.0.1 ") == "127.0.0.1"


@pytest.mark.parametrize(
    "value",
    ["0.0.0.0", "::", "100.64.0.10", "192.168.1.5", "::1", "localhost", ""],  # noqa: S104 refused input
)
def test_everything_else_is_refused(value):
    with pytest.raises(HubBindError, match="MLC_HUB_BIND"):
        hub_bind_host(value)
