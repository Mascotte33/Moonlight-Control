import pytest

from mlc.conformance.cli import main, parse


@pytest.mark.parametrize("flag", ["--timeout", "--pc-silent-after"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_non_finite_value_is_a_usage_error(flag, value, capsys):
    with pytest.raises(SystemExit) as exc:
        main([f"{flag}={value}"])
    assert exc.value.code == 2
    assert "finite and positive" in capsys.readouterr().err


def test_valid_values_still_parse():
    args = parse(["--timeout", "2.5", "--pc-silent-after", "3"])
    assert (args.timeout, args.pc_silent_after) == (2.5, 3.0)
