import ipaddress

import pytest

from mlc.agent.bind import BindAddressError, allowed_bind_host


@pytest.mark.parametrize(
    "value",
    [
        " 0.0.0.0 ",  # noqa: S104 refused input
        "\t::\n",
        "::ffff:0.0.0.0",
        "::ffff:100.64.0.1",
        "0:0:0:0:0:0:0:0",
        "127.1",
        "2130706433",
        "0x7f000001",
        "127.000.000.001",
        "255.255.255.255",
        "169.254.1.1",
        "fe80::1",
        "fd7a:115c:a1df:ffff::1",
        "100.64.0.1/10",
        "100.64.0.1:8787",
        "100.64.0.1,0.0.0.0",
        "127.0.0.1 0.0.0.0",
    ],
)
def test_disguised_wildcards_and_non_tailscale_forms_are_refused(value):
    with pytest.raises(BindAddressError):
        allowed_bind_host(value)


@pytest.mark.parametrize(
    "value",
    ["100.64.0.0", "100.127.255.255", "fd7a:115c:a1e0:ffff:ffff:ffff:ffff:ffff"],
)
def test_tailscale_range_boundaries_are_allowed(value):
    assert allowed_bind_host(value) == value


def test_returned_host_is_canonical_so_uvicorn_gets_exactly_what_was_checked():
    assert allowed_bind_host("FD7A:115C:A1E0:0:0:0:0:1") == "fd7a:115c:a1e0::1"


@pytest.mark.parametrize("second_octet", range(256))
def test_ipv4_policy_matches_the_cgnat_block_for_every_second_octet(second_octet):
    value = f"100.{second_octet}.1.1"
    inside = ipaddress.ip_address(value) in ipaddress.ip_network("100.64.0.0/10")
    if inside:
        assert allowed_bind_host(value) == value
    else:
        with pytest.raises(BindAddressError):
            allowed_bind_host(value)
