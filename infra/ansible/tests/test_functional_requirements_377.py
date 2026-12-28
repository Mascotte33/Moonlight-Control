import json
import os
import subprocess
from pathlib import Path

ANSIBLE = Path(__file__).parents[1]
DEAD_GALAXY = "http://127.0.0.1:9"


def test_fresh_install_needs_no_galaxy_server(tmp_path):
    target = tmp_path / "collections"
    env = os.environ | {
        "ANSIBLE_HOME": str(tmp_path / "home"),
        "ANSIBLE_COLLECTIONS_PATH": str(target),
        "ANSIBLE_GALAXY_SERVER": DEAD_GALAXY,
        "ANSIBLE_GALAXY_SERVER_LIST": "",
    }
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["ansible-galaxy", "collection", "install", "-r", "requirements.yml", "-p", str(target)],  # noqa: S607 - ansible-galaxy from the uv environment
        cwd=ANSIBLE,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    installed = {}
    for manifest in target.glob("ansible_collections/*/*/MANIFEST.json"):
        info = json.loads(manifest.read_text())["collection_info"]
        installed[f"{info['namespace']}.{info['name']}"] = info
    assert {name: info["version"] for name, info in installed.items()} == {
        "community.docker": "5.4.2",
        "community.library_inventory_filtering_v1": "1.1.5",
    }
    for info in installed.values():
        assert set(info["dependencies"]) <= set(installed)
