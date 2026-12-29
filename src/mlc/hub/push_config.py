from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass

from mlc.hub.push_keys import NAME as VAPID_KEY_FILE
from mlc.hub.push_keys import load_vapid_key
from mlc.hub.push_sender import PushSender
from mlc.hub.subscriptions import Subscriptions
from mlc.hub.token import HubTokenError, load_hub_token, outside_repo

ALERT_SECRET_FILE = "MLC_HUB_ALERT_SECRET_FILE"  # noqa: S105 name of a variable, not a secret
SUBSCRIPTIONS_FILE = "MLC_HUB_SUBSCRIPTIONS_FILE"
FILES = (VAPID_KEY_FILE, ALERT_SECRET_FILE, SUBSCRIPTIONS_FILE)
TEST_ORIGIN = "MLC_HUB_PUSH_TEST_ORIGIN"
DEFAULT_SUBJECT = "mailto:admin@example.com"


@dataclass(frozen=True)
class Push:
    sender: PushSender
    alert_secret: str


def load_push(env: Mapping[str, str], other_tokens: tuple[str, ...]) -> Push | None:
    missing = [name for name in FILES if not env.get(name)]
    if len(missing) == len(FILES):
        logging.getLogger("mlc.hub.push").warning("phone alerts are off: %s not set", FILES[0])
        return None
    if missing:
        raise HubTokenError(f"phone alerts need {', '.join(missing)} too")
    test_origin = env.get(TEST_ORIGIN) or None
    if test_origin and not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}", test_origin):
        raise HubTokenError(f"{TEST_ORIGIN} must be http://127.0.0.1:<port>")
    secret = load_hub_token(env[ALERT_SECRET_FILE], name=ALERT_SECRET_FILE, what="alert secret")
    if secret in other_tokens:
        raise HubTokenError("the alert secret must differ from the hub token and MLC_TOKEN")
    key = load_vapid_key(env[VAPID_KEY_FILE], env.get("MLC_HUB_VAPID_SUBJECT") or DEFAULT_SUBJECT)
    path = outside_repo(SUBSCRIPTIONS_FILE, env[SUBSCRIPTIONS_FILE], "subscriptions")
    return Push(PushSender(key, Subscriptions(path, key.public, test_origin)), secret)
