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


def test_agent_instructions_never_call_wsl_without_the_mlc_distro():
    root = SCRIPTS.parent / ".claude"
    unpinned = re.compile(r"\bwsl(\.exe)?\s+(?!-d Ubuntu-24\.04)\S+")
    offenders = [
        f"{doc.name}: {m.group(0)}"
        for doc in root.rglob("*")
        if doc.is_file() and doc.suffix in {".md", ".json", ".sh", ".ps1"}
        for m in unpinned.finditer(doc.read_text(encoding="utf-8"))
    ]
    assert offenders == []
