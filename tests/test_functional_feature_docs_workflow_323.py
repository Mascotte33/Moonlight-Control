import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/feature-docs.yml"


def load():
    data = yaml.safe_load(WORKFLOW.read_text())
    return data[True] if True in data else data["on"], data


def test_triggers_include_label_changes_and_ready_for_review():
    on, _ = load()
    types = set(on["pull_request"]["types"])
    assert {"labeled", "unlabeled", "synchronize", "opened", "ready_for_review"} <= types


def test_job_skips_drafts_and_pins_actions():
    _, data = load()
    job = data["jobs"]["feature-docs"]
    assert "draft" in job["if"]
    for step in job["steps"]:
        if "uses" in step:
            assert re.search(r"@[0-9a-f]{40}$", step["uses"])


def test_untrusted_values_pass_through_env_not_script():
    _, data = load()
    run_step = next(s for s in data["jobs"]["feature-docs"]["steps"] if "run" in s)
    assert "${{" not in run_step["run"]
    assert {"BASE", "LABELS"} <= set(run_step["env"])


def test_ci_yml_no_longer_runs_feature_docs():
    assert "check-feature-docs" not in (ROOT / ".github/workflows/ci.yml").read_text()


def test_gate_does_not_run_on_pushes_to_main():
    on, _ = load()
    assert set(on) == {"pull_request"}
