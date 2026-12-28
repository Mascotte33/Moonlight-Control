from __future__ import annotations

import ipaddress

LOOPBACK = ipaddress.ip_address("127.0.0.1")


class HubBindError(ValueError):
    pass


def hub_bind_host(value: str) -> str:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as exc:
        raise HubBindError(f"MLC_HUB_BIND={value!r} is not an IP address; use 127.0.0.1") from exc
    if address != LOOPBACK:
        raise HubBindError(
            f"MLC_HUB_BIND={value!r} refused: the hub binds 127.0.0.1 only; use `tailscale serve`"
        )
    return str(address)
