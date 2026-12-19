import shutil
import subprocess

import pytest

from mlc.conformance import cli

BAD = ["nan", "inf", "-inf", "0", "-1", "-0.5", "0.0"]


@pytest.mark.parametrize("flag", ["--timeout", "--pc-silent-after"])
@pytest.mark.parametrize("value", BAD)
def test_bad_number_exits_2_before_any_client_or_command(flag, value, monkeypatch, capsys):
    built = []
    monkeypatch.setattr(cli, "BotClient", lambda *a, **k: built.append(a))
    with pytest.raises(SystemExit) as exc:
        cli.main([f"{flag}={value}"])
    assert exc.value.code == 2
    assert built == []
    assert "finite and positive" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--timeout", "--pc-silent-after"])
@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_bad_number_exits_nonzero_fast_as_a_process(flag, value, tmp_path):
    proc = subprocess.run(  # noqa: S603 - fixed console script, parametrized numbers
        [shutil.which("mlc-contract-check"), f"{flag}={value}"],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=tmp_path,
    )
    assert proc.returncode == 2
    assert "PASS" not in proc.stdout and "FAIL" not in proc.stdout


def test_one_good_one_bad_still_rejected():
    with pytest.raises(SystemExit) as exc:
        cli.parse(["--timeout", "2", "--pc-silent-after=nan"])
    assert exc.value.code == 2
