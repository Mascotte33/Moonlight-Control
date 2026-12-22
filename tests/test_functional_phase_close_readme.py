import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load():
    path = ROOT / "scripts" / "ci" / "phase-close.py"
    spec = importlib.util.spec_from_file_location("phase_close_readme", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_both_checklists_ask_for_the_readme_for_every_phase_number():
    module = load()
    for number in (4, 5, 9):
        for text in (module.body(number, [], []), module.automated_body(number, [], [])):
            assert f"README.md is up to date before Phase {number + 1} starts" in text
            assert f"a Phase {number} section" in text
            assert "status table and line" in text


def test_readme_section_needs_a_heading_at_line_start():
    module = load()
    assert module.readme_has_section(5, "x\n### Phase 5: done\n")
    assert module.readme_has_section(5, "### Phase 5")
    assert not module.readme_has_section(5, "### Phase 55\n")
    assert not module.readme_has_section(5, "text ### Phase 5\n")
    assert not module.readme_has_section(5, "## Phase 5\n")
    assert not module.readme_has_section(5, "")


def test_converge_job_has_no_job_level_working_directory_and_same_timeout():
    import yaml

    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    assert "defaults" not in jobs["ansible-converge"]
    assert jobs["ansible-converge"]["timeout-minutes"] == jobs["ansible"]["timeout-minutes"]
    assert jobs["ansible-converge"]["if"] == jobs["ansible"]["if"]
    assert jobs["ansible-converge"]["runs-on"] == jobs["ansible"]["runs-on"]
