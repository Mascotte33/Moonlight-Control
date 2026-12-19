from pathlib import Path

FEATURES = Path(__file__).resolve().parent.parent / "verify" / "features" / "deploy.md"


def test_feature_map_describes_no_bot_and_failed_rollback() -> None:
    text = " ".join(FEATURES.read_text(encoding="utf-8").split())
    assert "no_bot" in text
    assert "rollback exited N, so the new release stays installed" in text
