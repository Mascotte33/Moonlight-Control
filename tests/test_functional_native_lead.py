import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
ALL_INTERFACES = ".".join(["0"] * 4)


def tracked_text_files():
    out = subprocess.run(  # noqa: S603 - fixed git argv
        [GIT, "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    for name in out.splitlines():
        path = ROOT / name
        if path.is_file() and path.suffix in {".md", ".py", ".yml", ".yaml", ".ps1", ".toml", ""}:
            yield path


def test_feature_map_and_verify_script_live_under_verify():
    assert (ROOT / "verify" / "scripts" / "mlc-verify").is_file()
    assert (ROOT / "verify" / "features").is_dir()
    assert list((ROOT / "verify" / "features").glob("*.md"))


def test_nothing_in_claude_dir_holds_feature_map_or_script():
    assert not (ROOT / ".claude" / "skills" / "verify-moonlight-control" / "features").exists()
    assert not (ROOT / ".claude" / "skills" / "verify-moonlight-control" / "scripts").exists()


def test_no_reference_to_old_verify_paths():
    pattern = re.compile(r"verify-moonlight-control/(features|scripts)")
    for path in tracked_text_files():
        if path.name == "test_functional_native_lead.py":
            continue
        assert not pattern.search(path.read_text(errors="ignore")), path


def test_claude_md_points_to_verify_features():
    assert "`verify/features/`" in (ROOT / "CLAUDE.md").read_text()


def test_mlc_verify_is_executable_and_prints_usage():
    script = ROOT / "verify" / "scripts" / "mlc-verify"
    result = subprocess.run(  # noqa: S603 - our own script
        [sys.executable, str(script)], capture_output=True, text=True
    )
    assert "mlc-verify launch" in (result.stdout + result.stderr)


def test_lead_runner_scripts_exist_and_never_bind_network():
    for name in (
        "install-postman-task.ps1",
        "postman.ps1",
        "start-builder.ps1",
        "start-auditor.ps1",
        "wait-inbox.ps1",
    ):
        text = (ROOT / "scripts" / "agents" / name).read_text()
        assert ALL_INTERFACES not in text


def test_lead_states_the_dispatcher_builder_limit():
    lead = (ROOT / ".claude" / "agents" / "lead.md").read_text()
    dispatch = (ROOT / "scripts" / "agents" / "dispatch.ps1").read_text()
    slots = re.search(r"\[int\]\$Slots = (\d+)", dispatch)
    assert slots
    assert re.search(rf"\b{slots.group(1)} at a time\b", lead)


def test_lead_names_every_heading_the_dispatcher_requires():
    lead = (ROOT / ".claude" / "agents" / "lead.md").read_text()
    dispatch = (ROOT / "scripts" / "agents" / "dispatch.ps1").read_text()
    headings = re.findall(r'\(\?m\)\^(## [^"]+)"', dispatch)
    assert len(headings) == 2
    for heading in headings:
        assert f"`{heading}`" in lead


def test_dispatcher_labels_the_issue_it_starts_in_progress():
    dispatch = (ROOT / "scripts" / "agents" / "dispatch.ps1").read_text()
    move = dispatch.index("--single-select-option-id $inProgress")
    label = dispatch.index("--add-label in-progress")
    start = dispatch.index("start-builder.ps1")
    assert move < label < start
    assert "from Backlog to Ready" in (ROOT / ".claude" / "agents" / "lead.md").read_text()
