from pathlib import Path

import yaml

GROUP_VARS = Path(__file__).resolve().parents[1] / "group_vars" / "laptops"


def laptops_vars() -> dict:
    merged: dict = {}
    for path in sorted(GROUP_VARS.glob("*.yml")):
        merged.update(yaml.safe_load(path.read_text()) or {})
    return merged


def test_group_vars_name_the_bot_account_so_site_yml_needs_no_extra_vars():
    assert "base_autologin_user" in laptops_vars()


def test_bot_account_is_neither_root_nor_the_controller_user():
    user = laptops_vars()["base_autologin_user"]
    assert user == "mascotte"
    assert user not in {"", "root", "kamil"}
