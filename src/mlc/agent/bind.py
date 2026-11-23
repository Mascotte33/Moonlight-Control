from __future__ import annotations

import ipaddress

LOOPBACK = ipaddress.ip_address("127.0.0.1")
TAILSCALE_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)


class BindAddressError(ValueError):
    pass


def allowed_bind_host(value: str) -> str:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as exc:
        raise BindAddressError(
            f"MLC_BIND={value!r} is not an IP address; use 127.0.0.1 or the Tailscale IP"
        ) from exc
    if address == LOOPBACK or any(address in net for net in TAILSCALE_NETWORKS):
        return str(address)
    raise BindAddressError(f"MLC_BIND={value!r} refused: only 127.0.0.1 or a Tailscale IP")
