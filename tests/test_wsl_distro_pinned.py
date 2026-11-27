import re
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_every_wsl_call_names_the_mlc_distro_never_the_default_game_distro():
    offenders = []
    for script in SCRIPTS.rglob("*.ps1"):
        for number, line in enumerate(script.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bwsl(\.exe)?\b", line) and "Ubuntu-24.04" not in line:
                if re.search(r"\bwsl(\.exe)?\s+-|Start-Process\s+wsl", line):
                    offenders.append(f"{script.name}:{number}: {line.strip()}")
    assert offenders == []
