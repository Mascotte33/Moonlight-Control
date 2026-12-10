import configparser

from test_functional_bot_service_exec_start_148 import run_play


def test_ansible_renders_the_worker_unit_with_the_bot_repo_root_as_working_directory(tmp_path):
    result = run_play(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    text = (tmp_path / "moonlight-bot.service").read_text()
    assert [line for line in text.splitlines() if line.startswith("WorkingDirectory")] == [
        "WorkingDirectory=/home/mascotte/Moonlight"
    ]
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string(text)
    assert unit["Service"]["WorkingDirectory"] == "/home/mascotte/Moonlight"
    release = unit["Service"]["ExecStopPost"]
    assert release.startswith("/usr/local/libexec/moonlight-release-inputs ")
