from pathlib import Path

FEATURES = Path(__file__).resolve().parent.parent / "verify" / "features" / "deploy.md"


def test_feature_map_describes_no_bot_and_failed_rollback() -> None:
    text = " ".join(FEATURES.read_text(encoding="utf-8").split())
    assert "no_bot" in text
    assert "rollback exited N, so the new release stays installed" in text


def test_feature_map_lists_the_fresh_host_cases() -> None:
    text = " ".join(FEATURES.read_text(encoding="utf-8").split())
    assert "check_fresh_host_in_container.py" in text
    for case in (
        "without `uv.lock` is refused before any change",
        "`--check` first installs of `bot_release` and `agent_service` pass",
        "a first bot install with the bot inactive (no previous release)",
        "`mlc-deploy agent <sha>` first install with no bot passes its check",
        "a `firmware_flash` with the bot inactive verifies and leaves it stopped",
    ):
        assert case in text
