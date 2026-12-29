from __future__ import annotations

import json

import pytest
from hub_push_kit import make_sender

from mlc.hub.subscription import Subscription
from mlc.hub.subscriptions import Subscriptions
from mlc.observability.fake_push import FakePush


@pytest.fixture
def push():
    service = FakePush()
    service.start()
    yield service
    service.stop()


def test_a_mixed_file_keeps_only_phones_of_the_current_key(tmp_path, push):
    sender = make_sender(push, tmp_path, "first", "second")
    path = tmp_path / "subscriptions.json"
    good = json.loads(path.read_text())
    stale = [
        push.subscription(name) | {"vapid": vapid}
        for name, vapid in (("a", None), ("b", 3), ("c", ["x"]), ("d", "old-key"))
    ]
    path.write_text(json.dumps([stale[0], good[0], *stale[1:3], good[1], stale[3]]))
    store = Subscriptions(path, sender.key.public, push.origin)
    assert [phone.endpoint for phone in store.all()] == [row["endpoint"] for row in good]

    store.add(Subscription.model_validate(push.subscription("third")))
    rows = json.loads(path.read_text())
    assert len(rows) == 3
    assert {row["vapid"] for row in rows} == {sender.key.public}
