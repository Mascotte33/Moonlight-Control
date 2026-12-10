import configparser
import subprocess

from test_functional_bot_service_exec_start_148 import run_play


def unit_text(tmp_path, extra=None) -> str:
    result = run_play(tmp_path, extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return (tmp_path / "moonlight-bot.service").read_text()


def service(text: str) -> configparser.SectionProxy:
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string(text)
    return unit["Service"]


def test_worker_working_directory_is_the_parent_of_the_bot_venv_in_exec_start(tmp_path):
    svc = service(unit_text(tmp_path))
    assert "{{" not in svc["WorkingDirectory"]
    assert svc["ExecStart"].startswith(svc["WorkingDirectory"] + "/.venv/bin/python ")


def test_working_directory_follows_the_autologin_user(tmp_path):
    svc = service(unit_text(tmp_path, ["-e", "base_autologin_user=bob"]))
    assert svc["WorkingDirectory"] == "/home/bob/Moonlight"
    assert svc["ExecStart"].startswith("/home/bob/Moonlight/.venv/")


def test_empty_override_on_a_worker_leaves_the_line_out_and_keeps_release(tmp_path):
    text = unit_text(tmp_path, ["-e", "bot_service_working_directory=''"])
    assert "WorkingDirectory" not in text
    assert "\n\n\n" not in text
    svc = service(text)
    assert (
        svc["ExecStopPost"] == "/usr/local/libexec/moonlight-release-inputs /dev/moonlight-arduino"
    )


def test_working_directory_sits_in_the_service_section_before_exec_start(tmp_path):
    lines = unit_text(tmp_path).splitlines()
    section = lines.index("[Service]")
    wd = lines.index("WorkingDirectory=/home/mascotte/Moonlight")
    assert section < wd < next(i for i, line in enumerate(lines) if line.startswith("ExecStart="))
    assert sum(line.startswith("WorkingDirectory") for line in lines) == 1


def test_working_directory_never_turns_live_on(tmp_path):
    text = unit_text(tmp_path)
    assert "live" not in text.lower()
    assert "--start" not in service(text)["ExecStart"].split()


def test_systemd_accepts_the_rendered_working_directory(tmp_path):
    text = unit_text(tmp_path)
    unit = tmp_path / "moonlight-bot.service"
    result = subprocess.run(  # noqa: S603 - fixed systemd-analyze argv built by the test
        ["/usr/bin/systemd-analyze", "verify", "--man=no", str(unit)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert "WorkingDirectory" not in output, output
    assert "WorkingDirectory=/home/mascotte/Moonlight" in text
