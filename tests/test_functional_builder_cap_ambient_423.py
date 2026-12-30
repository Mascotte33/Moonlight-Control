import pytest
import test_moonlight_builder_launch as subject

pytestmark = subject.pytestmark

SETTING = "PYTEST_XDIST_AUTO_NUM_WORKERS=5 "


@pytest.mark.parametrize("round_", [0, 1, 2, 3])
@pytest.mark.parametrize("repo", ["", "Mascotte33/Moonlight"])
def test_cap_check_fails_inside_a_builder_when_the_script_loses_the_setting(
    tmp_path, monkeypatch, repo, round_
):
    source = (subject.AGENTS / "start-builder.ps1").read_text()
    assert source.count(SETTING) == 1
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "start-builder.ps1").write_text(source.replace(SETTING, ""))
    monkeypatch.setattr(subject, "AGENTS", agents)
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "5")
    with pytest.raises(AssertionError, match="'99' == '5'"):
        subject.test_every_builder_caps_its_test_workers(tmp_path, repo, round_)


def test_regression_check_fails_when_launch_passes_the_callers_setting_through(
    tmp_path, monkeypatch
):
    run = subject.subprocess.run

    def without_override(args, **kwargs):
        kwargs["env"] = kwargs["env"] | {
            "PYTEST_XDIST_AUTO_NUM_WORKERS": subject.os.environ["PYTEST_XDIST_AUTO_NUM_WORKERS"]
        }
        return run(args, **kwargs)

    monkeypatch.setattr(subject.subprocess, "run", without_override)
    with pytest.raises(AssertionError, match="'5' == '99'"):
        subject.test_caps_its_test_workers_check_ignores_the_callers_setting(tmp_path, monkeypatch)
