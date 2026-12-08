import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / "verify" / "features"
SCRIPT = ROOT / "verify" / "scripts" / "mlc-verify"
EVIDENCE = ROOT / ".verify-evidence"
CONTRACT = [
    "Sub-features",
    "How to get to it (user POV)",
    "Driving it with mlc-verify",
    "Gotchas",
]


def run_verify(*args):
    return subprocess.run(  # noqa: S603 - our own script, fixed argv
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False
    )


def test_index_links_infra_base_with_matching_title():
    index = (FEATURES / "README.md").read_text()
    entry = re.search(r"^- \[([^\]]+)\]\(\./infra-base\.md\)", index, re.MULTILINE)
    assert entry
    page = (FEATURES / "infra-base.md").read_text()
    assert page.splitlines()[0] == f"# {entry.group(1)}"


def test_infra_base_follows_feature_entry_contract():
    page = (FEATURES / "infra-base.md").read_text()
    sections = re.findall(r"^## (.+)$", page, re.MULTILINE)
    assert sections == CONTRACT


def test_infra_base_names_every_sub_feature_the_converge_proves():
    page = (FEATURES / "infra-base.md").read_text()
    for feature in (
        "base-x11-autologin",
        "base-no-blanking",
        "base-no-lid-sleep",
        "base-x11-capture-libs",
        "base-idempotent",
        "base-preflight",
    ):
        assert f"`{feature}`" in page


def test_usage_lists_ansible_subcommand():
    result = run_verify()
    assert "mlc-verify ansible <name>" in result.stdout + result.stderr


def test_ansible_subcommand_runs_the_ci_converge_script():
    text = SCRIPT.read_text()
    assert '"scripts" / "ci" / "ansible-converge.sh"' in text
    assert (ROOT / "scripts" / "ci" / "ansible-converge.sh").is_file()
    assert "bash scripts/ci/ansible-converge.sh" in (ROOT / ".github/workflows/ci.yml").read_text()


def test_ansible_without_name_fails_and_writes_no_evidence():
    before = set(EVIDENCE.glob("ansible-*")) if EVIDENCE.exists() else set()
    result = run_verify("ansible")
    after = set(EVIDENCE.glob("ansible-*")) if EVIDENCE.exists() else set()
    assert result.returncode != 0
    assert after == before


def test_feature_map_uses_machine_wording_for_base_role():
    page = (FEATURES / "infra-base.md").read_text()
    assert "laptop" not in page.split("## Driving it with mlc-verify")[0].replace("`laptops`", "")
