from __future__ import annotations

import json
from pathlib import Path

import pytest
from hub_push_kit import pem
from pydantic import ValidationError

from mlc.hub.push_config import load_push
from mlc.hub.subscription import Subscription, push_origin_allowed
from mlc.hub.subscriptions import MAX_SUBSCRIPTIONS, Subscriptions, TooManySubscriptions
from mlc.hub.token import REPO_ROOT, HubTokenError
from mlc.observability.fake_push import FakePush

SECRET = "alert-secret-" + "a" * 32
ORIGIN = "http://127.0.0.1:9"


@pytest.fixture
def phone():
    push = FakePush()
    push.stop()

    def make(name="one", **changes):
        return push.subscription() | {"endpoint": f"{ORIGIN}/{name}"} | changes

    return make


def store(folder, vapid="key-1"):
    return Subscriptions(folder / "subscriptions.json", vapid, ORIGIN)


def test_subscriptions_survive_a_restart_without_copies(tmp_path, phone):
    first = store(tmp_path)
    for name in ("one", "two", "one"):
        first.add(Subscription.model_validate(phone(name)))
    again = store(tmp_path)
    assert again.all() == first.all()
    assert len(again.all()) == 2
    again.remove(f"{ORIGIN}/one")
    again.remove(f"{ORIGIN}/unknown")
    assert [s.endpoint for s in store(tmp_path).all()] == [f"{ORIGIN}/two"]
    assert [p.name for p in tmp_path.iterdir()] == ["subscriptions.json"]


def test_the_list_has_a_limit_but_a_known_phone_can_renew(tmp_path, phone):
    full = store(tmp_path)
    for number in range(MAX_SUBSCRIPTIONS):
        full.add(Subscription.model_validate(phone(str(number))))
    with pytest.raises(TooManySubscriptions):
        full.add(Subscription.model_validate(phone("extra")))
    full.add(Subscription.model_validate(phone("0")))
    assert len(full.all()) == MAX_SUBSCRIPTIONS


def test_malformed_rows_are_skipped_and_good_ones_kept(tmp_path, phone, caplog):
    rows = [None, 3, {}, phone("bad", keys={}), phone(endpoint="https://evil.example/x")]
    rows.append(phone(vapid="key-1"))
    (tmp_path / "subscriptions.json").write_text(json.dumps(rows))
    assert [s.endpoint for s in store(tmp_path).all()] == [f"{ORIGIN}/one"]
    assert caplog.text.count("skipped") == 5


def test_phones_of_another_vapid_key_are_dropped_and_free_their_place(tmp_path, phone, caplog):
    old = store(tmp_path, "old-key")
    for number in range(MAX_SUBSCRIPTIONS):
        old.add(Subscription.model_validate(phone(str(number))))
    new = store(tmp_path, "new-key")
    assert new.all() == []
    assert caplog.text.count("another VAPID key") == MAX_SUBSCRIPTIONS
    assert ORIGIN not in caplog.text
    new.add(Subscription.model_validate(phone("0")))
    assert [s.endpoint for s in store(tmp_path, "new-key").all()] == [f"{ORIGIN}/0"]


def test_a_row_without_a_vapid_key_is_dropped(tmp_path, phone):
    (tmp_path / "subscriptions.json").write_text(json.dumps([phone()]))
    assert store(tmp_path).all() == []


@pytest.mark.parametrize("text", ["", "{", "{}", "3", "null"])
def test_a_malformed_file_stops_the_start(tmp_path, text):
    (tmp_path / "subscriptions.json").write_text(text)
    with pytest.raises(HubTokenError):
        store(tmp_path)


def test_a_failed_write_keeps_the_old_list(tmp_path, phone, monkeypatch):
    kept = store(tmp_path)
    kept.add(Subscription.model_validate(phone()))

    def broken(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("mlc.hub.subscriptions.os.replace", broken)
    with pytest.raises(OSError, match="No space"):
        kept.add(Subscription.model_validate(phone("two")))
    assert len(kept.all()) == 1
    assert [p.name for p in tmp_path.iterdir()] == ["subscriptions.json"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://fcm.googleapis.com/fcm/send/x",
        "https://web.push.apple.com/x",
        "https://updates.push.services.mozilla.com/wpush/v2/x",
        "https://db5p.notify.windows.com/w/?token=x",
        "https://fcm.googleapis.com:443/x",
    ],
)
def test_real_push_services_are_allowed(endpoint):
    assert push_origin_allowed(endpoint, None)


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "http://fcm.googleapis.com/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evilfcm.googleapis.com/x",
        "https://user@fcm.googleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://fcm.googleapis.com:bad/x",
        "https://fcm.googleapis.com\\@evil.example/x",
        "https://fcm.googleapis.com/x y",
        "https://[::1/x",
        "http://127.0.0.1:9/x",
        "http://169.254.169.254/latest",
        "file:///etc/passwd",
    ],
)
def test_other_addresses_are_refused(endpoint):
    assert not push_origin_allowed(endpoint, None)


@pytest.mark.parametrize(
    "keys",
    [
        {},
        {"p256dh": "", "auth": ""},
        {"p256dh": "BA" + "A" * 85, "auth": "A" * 22},
        {"p256dh": "%%%", "auth": "A" * 22},
        {"p256dh": "A" * 101, "auth": "A" * 22},
    ],
)
def test_bad_keys_are_refused(phone, keys):
    with pytest.raises(ValidationError):
        Subscription.model_validate(phone(keys=keys))


def test_a_short_auth_secret_is_refused(phone):
    keys = phone()["keys"] | {"auth": "AAAA"}
    with pytest.raises(ValidationError):
        Subscription.model_validate(phone(keys=keys))


@pytest.fixture
def env(tmp_path):
    (tmp_path / "vapid.pem").write_bytes(pem())
    (tmp_path / "secret").write_text(SECRET)
    return {
        "MLC_HUB_VAPID_KEY_FILE": str(tmp_path / "vapid.pem"),
        "MLC_HUB_ALERT_SECRET_FILE": str(tmp_path / "secret"),
        "MLC_HUB_SUBSCRIPTIONS_FILE": str(tmp_path / "subscriptions.json"),
    }


def test_alerts_are_off_without_settings_and_on_with_all(env):
    assert load_push({}, ()) is None
    push = load_push(env, ("other",))
    assert push.alert_secret == SECRET
    assert push.sender.key.subject == "mailto:admin@example.com"


def test_a_new_vapid_key_file_drops_the_old_phones(env, phone):
    settings = env | {"MLC_HUB_PUSH_TEST_ORIGIN": ORIGIN}
    load_push(settings, ()).sender.subscriptions.add(Subscription.model_validate(phone()))
    assert len(load_push(settings, ()).sender.subscriptions.all()) == 1
    Path(env["MLC_HUB_VAPID_KEY_FILE"]).write_bytes(pem())
    assert load_push(settings, ()).sender.subscriptions.all() == []


@pytest.mark.parametrize("index", [0, 1, 2])
def test_a_missing_setting_is_named(env, index):
    name = list(env)[index]
    with pytest.raises(HubTokenError, match=name):
        load_push(env | {name: ""}, ())


def test_the_alert_secret_must_not_be_another_token(env):
    with pytest.raises(HubTokenError, match="differ") as error:
        load_push(env, ("other", SECRET))
    assert SECRET not in str(error.value)


def test_the_subscriptions_must_live_outside_the_repo(env):
    path = str(REPO_ROOT / "subscriptions.json")
    with pytest.raises(HubTokenError):
        load_push(env | {"MLC_HUB_SUBSCRIPTIONS_FILE": path}, ())


@pytest.mark.parametrize(
    "origin",
    ["http://0.0.0.0:9", "http://127.0.0.1", "http://127.0.0.1:9/", "https://evil.example"],
)
def test_the_test_origin_is_loopback_only(env, origin):
    with pytest.raises(HubTokenError, match="TEST_ORIGIN"):
        load_push(env | {"MLC_HUB_PUSH_TEST_ORIGIN": origin}, ())
