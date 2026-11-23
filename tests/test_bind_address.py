import pytest

from mlc.agent.bind import BindAddressError, allowed_bind_host


@pytest.mark.parametrize(
    "value",
    ["127.0.0.1", "100.64.0.1", "100.101.102.103", "100.127.255.254", "fd7a:115c:a1e0::1"],
)
def test_loopback_and_tailscale_addresses_are_allowed(value):
    assert allowed_bind_host(value) == value


def test_surrounding_whitespace_is_ignored():
    assert allowed_bind_host(" 100.80.1.2\n") == "100.80.1.2"


@pytest.mark.parametrize(
    "value",
    [
        "0.0.0.0",  # noqa: S104 refused input
        "::",
        "0",
        "",
        "*",
        "localhost",
        "::1",
        "127.0.0.2",
        "::ffff:127.0.0.1",
        "192.168.1.10",
        "10.0.0.5",
        "100.63.255.255",
        "100.128.0.1",
        "fd7a:115c:a1e1::1",
        "laptop-01.tailnet.ts.net",
    ],
)
def test_wildcard_lan_and_names_are_refused(value):
    with pytest.raises(BindAddressError):
        allowed_bind_host(value)
