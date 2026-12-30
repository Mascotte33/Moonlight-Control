import importlib.util
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase import derived_starts, milestone_phases  # noqa: E402 - sibling script, not a package

spec = importlib.util.spec_from_file_location("phase_close", HERE / "phase-close.py")
phase_close = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phase_close)


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    items = phase_close.fetch(f"repos/{repo}/issues?state=all&per_page=100")
    if not items:
        sys.exit("GitHub returned no issues")
    print(json.dumps(derived_starts(milestone_phases(items))))


if __name__ == "__main__":
    main()
