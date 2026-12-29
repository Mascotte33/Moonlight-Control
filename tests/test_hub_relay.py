from __future__ import annotations

from configparser import RawConfigParser
from pathlib import Path

import yaml

INFRA = Path(__file__).resolve().parents[1] / "infra"


class Repeated(dict):
    def __setitem__(self, key, value):
        if isinstance(value, list) and key in self:
            self[key].extend(value)
        else:
            super().__setitem__(key, value)


def unit(name: str) -> RawConfigParser:
    parser = RawConfigParser(strict=False, dict_type=Repeated, delimiters=("=",))
    parser.optionxform = str
    parser.read_string((INFRA / "hub" / name).read_text())
    return parser


def test_relay_is_reachable_only_from_the_internal_network() -> None:
    compose = yaml.safe_load((INFRA / "observability" / "compose.yml").read_text())
    relay = compose["services"]["hub-relay"]
    assert "ports" not in relay
    assert "network_mode" not in relay
    assert relay["networks"] == ["hub"]
    assert compose["networks"]["hub"] == {"internal": True}
    members = {n for n, s in compose["services"].items() if "hub" in s.get("networks", [])}
    assert members == {"alertmanager", "hub-relay"}


def test_relay_user_owns_the_socket_and_nobody_else_can_open_it() -> None:
    compose = yaml.safe_load((INFRA / "observability" / "compose.yml").read_text())
    socket = unit("mlc-hub-relay.socket")["Socket"]
    uid, gid = compose["services"]["hub-relay"]["user"].split(":")
    assert (socket["SocketUser"], socket["SocketGroup"], socket["SocketMode"]) == (uid, gid, "0600")
    assert socket["ListenStream"] == "/run/mlc-hub/hub.sock"


def test_hub_and_relay_stay_on_loopback() -> None:
    relay = unit("mlc-hub-relay.service")["Service"]["ExecStart"]
    assert relay.split()[1:] == ["127.0.0.1:8788"]
    hub = unit("mlc-hub.service")["Service"]["Environment"].splitlines()
    assert "MLC_HUB_BIND=127.0.0.1" in hub
    assert "MLC_HUB_PORT=8788" in hub


def test_hub_secrets_come_from_credentials_and_no_test_origin_is_set() -> None:
    text = (INFRA / "hub" / "mlc-hub.service").read_text()
    hub = unit("mlc-hub.service")["Service"]
    loaded = {line.split(":")[0] for line in hub["LoadCredential"].splitlines()}
    assert loaded == {"hub_token", "hub_alert_secret", "vapid.pem", "agents.json"}
    env = dict(line.split("=", 1) for line in hub["Environment"].splitlines())
    for name in ("TOKEN_FILE", "ALERT_SECRET_FILE", "VAPID_KEY_FILE", "TARGETS"):
        folder, _, file = env[f"MLC_HUB_{name}"].partition("/")
        assert folder == "%d"
        assert file in loaded
    assert "PUSH_TEST_ORIGIN" not in text
    assert "MLC_TOKEN=" not in text
