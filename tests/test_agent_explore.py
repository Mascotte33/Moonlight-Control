"""Property-based checks of the agent's read path (the Bombadil idea).

Hypothesis writes whatever the bot (or a crash halfway through a write) might
leave in the state file, and checks that /health and /state never fail, always
agree with each other, and report "ok" only for a contract-valid, fresh snapshot.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from mlc.agent.app import STALE_AFTER_S, create_app
from mlc.sim.fake_bot import SCENARIOS, FakeBot

STATUSES = {"no_bot", "invalid", "stale", "ok"}


@st.composite
def state_files(draw: st.DrawFn) -> tuple[bytes | None, str]:
    """(file contents or None for no file, the status the agent must report)."""
    kind = draw(st.sampled_from(["missing", "snapshot", "truncated", "garbage", "json"]))
    if kind == "missing":
        return None, "no_bot"
    if kind == "garbage":
        return draw(st.binary(max_size=64)), "invalid?"
    if kind == "json":
        value = draw(st.dictionaries(st.text(max_size=8), st.integers(), max_size=4))
        return json.dumps(value).encode(), "invalid"
    bot = FakeBot(scenario=draw(st.sampled_from(SCENARIOS)), seed=draw(st.integers(0, 99)))
    age = draw(st.sampled_from([0.0, 1.0, STALE_AFTER_S + 1, 3600.0, -30.0]))
    cut = draw(st.floats(0, 1, exclude_max=True))  # drawn before the clock is read
    body = json.dumps(bot.step(now=time.time() - age)).encode()
    if kind == "truncated":
        return body[: int(cut * len(body))], "invalid"
    return body, "stale" if age > STALE_AFTER_S else "ok"


@settings(max_examples=150, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(state_files())
def test_health_and_state_agree(case: tuple[bytes | None, str]) -> None:
    content, expected = case
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "state.json"
        if content is not None:
            path.write_bytes(content)
        client = TestClient(create_app(path), raise_server_exceptions=False)
        health, state = client.get("/health"), client.get("/state")
    assert health.status_code == 200, health.text
    assert state.status_code == 200, state.text
    status = health.json()["bot"]
    assert status in STATUSES
    assert state.json()["status"] == status
    if expected == "invalid?":  # random bytes are almost never a valid snapshot
        assert status == "invalid"
    else:
        assert status == expected
    if status in {"no_bot", "invalid"}:
        assert state.json()["snapshot"] is None
