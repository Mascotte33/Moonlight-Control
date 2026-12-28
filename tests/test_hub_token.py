import secrets

import pytest

from mlc.hub.token import REPO_ROOT, HubTokenError, load_hub_token


def write(path, text):
    path.write_text(text)
    return str(path)


def test_token_outside_repo_is_read_and_stripped(tmp_path):
    token = secrets.token_hex(32)
    assert load_hub_token(write(tmp_path / "hub.token", token + "\n")) == token


def test_token_file_inside_repo_is_refused(tmp_path):
    repo = tmp_path / "repo"
    (repo / "infra").mkdir(parents=True)
    path = write(repo / "infra" / "hub.token", secrets.token_hex(32))
    with pytest.raises(HubTokenError, match="outside the repo"):
        load_hub_token(path, repo_root=repo)


def test_real_repo_is_the_default_root():
    with pytest.raises(HubTokenError, match="outside the repo"):
        load_hub_token(str(REPO_ROOT / "pyproject.toml"))
    assert (REPO_ROOT / "src" / "mlc" / "hub").is_dir()


def test_symlink_into_repo_is_refused(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    target = write(repo / "hub.token", secrets.token_hex(32))
    link = tmp_path / "link.token"
    link.symlink_to(target)
    with pytest.raises(HubTokenError, match="outside the repo"):
        load_hub_token(str(link), repo_root=repo)


@pytest.mark.parametrize("value", [None, ""])
def test_unset_is_refused(value):
    with pytest.raises(HubTokenError, match="not set"):
        load_hub_token(value)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(HubTokenError, match="not readable"):
        load_hub_token(str(tmp_path / "missing"))


@pytest.mark.parametrize(
    ("text", "match"),
    [("short", "too short"), ("a" * 20 + " " + "b" * 20, "without spaces"), ("ż" * 40, "ASCII")],
)
def test_weak_tokens_are_refused(tmp_path, text, match):
    with pytest.raises(HubTokenError, match=match):
        load_hub_token(write(tmp_path / "hub.token", text))
