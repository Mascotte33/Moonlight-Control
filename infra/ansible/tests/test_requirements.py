import re
from pathlib import Path

import yaml

REQUIREMENTS = Path(__file__).parents[1] / "requirements.yml"


def test_collections_install_from_pinned_git_commits_without_galaxy():
    collections = yaml.safe_load(REQUIREMENTS.read_text())["collections"]
    assert collections
    for collection in collections:
        assert collection["type"] == "git"
        assert collection["name"].startswith("https://github.com/ansible-collections/")
        assert re.fullmatch(r"[0-9a-f]{40}", collection["version"])
