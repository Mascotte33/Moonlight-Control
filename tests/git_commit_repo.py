import subprocess

BASE_FILES = {
    "src/moonlight_control/agent/app.py": "app\n",
    "src/moonlight_control/safety/estop.py": "estop\n",
    "src/a.py": "a\n",
    "scripts/ci/pr-gate.sh": "gate\n",
    ".github/workflows/functional-test.yml": "wf\n",
    "tests/test_a.py": "t\n",
}


def _git(repo, *args):
    return subprocess.run(  # noqa: S603 - fixed git argv in a temp repo
        ["git", "-C", str(repo), *args],  # noqa: S607 - git from PATH
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_commit(root, message, write=(), delete=(), rename=(), merge=False):
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    for path, text in BASE_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    if merge:
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / "tests" / "test_side.py").write_text("s\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "side")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "-m", message, "side")
        return repo, _git(repo, "rev-parse", "HEAD^1"), _git(repo, "rev-parse", "HEAD")
    for path in write:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(f"changed {path}\n")
    for path in delete:
        _git(repo, "rm", "-q", path)
    for old, new in rename:
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        _git(repo, "mv", old, new)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return repo, _git(repo, "rev-parse", "HEAD^"), _git(repo, "rev-parse", "HEAD")


def make_main_merge(root, edit_merge=False, main_ref=True):
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    for path, text in BASE_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "src/a.py").write_text("feature\n")
    _git(repo, "commit", "-q", "-am", "feature")
    own = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    (repo / "tests/test_a.py").write_text("main moved\n")
    _git(repo, "commit", "-q", "-am", "main")
    if main_ref:
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "feature")
    _git(repo, "merge", "-q", "--no-ff", "--no-commit", "main")
    if edit_merge:
        (repo / "src/a.py").write_text("sneaked in\n")
        _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Merge main")
    return repo, own, _git(repo, "rev-parse", "HEAD")


def make_rebase(root, change_patch=False, extra_commit=False, drop_commit=False):
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    for path, text in BASE_FILES.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "src/a.py").write_text("feature\n")
    _git(repo, "commit", "-q", "-am", "feature")
    if drop_commit:
        (repo / "src/b.py").write_text("b\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "second")
    old = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    (repo / "tests/test_a.py").write_text("main moved\n")
    _git(repo, "commit", "-q", "-am", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "-b", "rebased")
    (repo / "src/a.py").write_text("sneaked in\n" if change_patch else "feature\n")
    _git(repo, "commit", "-q", "-am", "feature")
    if extra_commit:
        (repo / "src/b.py").write_text("b\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "more")
    return repo, old, _git(repo, "rev-parse", "HEAD")


def make_rebase_via_origin(root, old_available=True):
    (root / "work").mkdir()
    work, old, head = make_rebase(root / "work")
    bare = root / "origin.git"
    _git(root, "init", "-q", "--bare", str(bare))
    _git(root, f"--git-dir={bare}", "config", "uploadpack.allowAnySHA1InWant", "true")
    _git(work, "remote", "add", "origin", str(bare))
    _git(work, "push", "-q", "origin", "main")
    if old_available:
        _git(work, "push", "-q", "origin", f"{old}:refs/heads/feature")
    _git(work, "push", "-q", "--force", "origin", f"{head}:refs/heads/feature")
    clone = root / "repo"
    _git(root, "clone", "-q", "--no-tags", "-b", "feature", f"file://{bare}", str(clone))
    _git(clone, "config", "user.email", "t@example.invalid")
    _git(clone, "config", "user.name", "t")
    return clone, old, head
