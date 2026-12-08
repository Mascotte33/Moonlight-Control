import re
from pathlib import Path

import yaml

ROLE = Path(__file__).resolve().parents[1] / "infra" / "ansible" / "roles" / "base"


def capture_libraries() -> dict[str, str]:
    return yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())[
        "base_x11_capture_libraries"
    ]


def test_each_package_follows_the_debian_name_of_the_library_it_resolves():
    for library, package in capture_libraries().items():
        assert re.fullmatch(rf"lib{re.escape(library.lower())}-?\d+", package), (library, package)


def test_capture_packages_are_distinct_one_per_library():
    packages = list(capture_libraries().values())
    assert len(packages) == len(set(packages)) == 8


def test_capture_libraries_install_after_preflight_so_a_failed_preflight_changes_nothing():
    imports = [
        t["ansible.builtin.import_tasks"]
        for t in yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())
    ]
    assert imports.index("preflight.yml") < imports.index("capture_libs.yml")


def test_capture_task_file_only_installs_packages():
    tasks = yaml.safe_load((ROLE / "tasks" / "capture_libs.yml").read_text())
    assert [set(t) - {"name"} for t in tasks] == [{"ansible.builtin.apt"}]
    assert tasks[0]["ansible.builtin.apt"]["state"] == "present"
