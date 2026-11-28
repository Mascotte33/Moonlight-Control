import json
from pathlib import Path

SETTINGS = Path(__file__).resolve().parents[1] / "scripts" / "agents" / "builder-settings.json"


def test_builder_can_never_merge_approve_force_push_or_write_agent_config():
    deny = json.loads(SETTINGS.read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in (
        "Bash(gh pr merge *)",
        "Bash(gh pr review *)",
        "Bash(gh secret *)",
        "Bash(git push --force *)",
        "Bash(git push -f *)",
        "Bash(git push origin main*)",
        "Bash(sudo *)",
        "Bash(wsl *)",
        "Edit(.claude/**)",
        "Write(.claude/**)",
    ):
        assert rule in deny
