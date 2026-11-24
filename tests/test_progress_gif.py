import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "progress-gif.yml"
WORKFLOW = WORKFLOW_PATH.read_text()
TAPE = (ROOT / "scripts" / "progress" / "progress.tape").read_text()
PUBLISH = ROOT / "scripts" / "ci" / "progress-publish.sh"
GIT = shutil.which("git") or "git"
BASH = shutil.which("bash") or "bash"


def triggers() -> dict:
    parsed = yaml.safe_load(WORKFLOW)
    return parsed.get("on") or parsed[True]


def test_runs_sunday_and_can_be_dispatched():
    on = triggers()
    assert "workflow_dispatch" in on
    crons = [item["cron"] for item in on["schedule"]]
    assert crons and all(c.split()[4] == "0" for c in crons)


def test_warsaw_seven_oclock_gate_covers_both_utc_offsets():
    hours = {c["cron"].split()[1] for c in triggers()["schedule"]}
    assert hours == {"5", "6"}
    assert "TZ=Europe/Warsaw" in WORKFLOW
    assert '"07"' in WORKFLOW


def test_vhs_version_is_pinned_and_verified():
    assert re.search(r'VHS_VERSION: "\d+\.\d+\.\d+"', WORKFLOW)
    assert "sha256sum -c" in WORKFLOW
    assert "latest" not in WORKFLOW


def test_workflow_starts_fake_stack_and_records_the_one_tape():
    assert "mlc-verify launch hunt" in WORKFLOW
    assert "vhs scripts/progress/progress.tape" in WORKFLOW
    assert len(list((ROOT / "scripts" / "progress").glob("*.tape"))) == 1


def test_pull_requests_never_publish():
    publish = [
        s
        for s in yaml.safe_load(WORKFLOW)["jobs"]["record"]["steps"]
        if "progress-publish" in s.get("run", "")
    ]
    assert len(publish) == 1
    assert "github_event_name != 'pull_request'" in publish[0]["if"].replace(
        "github.event_name", "github_event_name"
    )


def test_workflow_and_tape_never_enable_live_mode_or_wildcard_bind():
    for text in (WORKFLOW, TAPE):
        assert "0.0.0.0" not in text  # noqa: S104 asserting its absence
        assert not re.search(r"live_mode\W+true", text, re.I)
        assert "live-mode" not in text


def test_tape_talks_only_to_loopback_and_shows_state_stop_and_release():
    assert "127.0.0.1" in TAPE
    assert "localhost" not in TAPE
    assert "/state" in TAPE
    assert "mlc-verify cmd estop" in TAPE
    assert re.search(r"mlc-verify serial \S+ .* X\b", TAPE)
    assert "Output progress.gif" in TAPE


def test_tape_waits_on_the_whole_screen_not_the_prompt_line():
    waits = re.findall(r"^Wait\S*", TAPE, re.M)
    assert waits
    assert all(w.startswith("Wait+Screen") for w in waits)


def test_tape_is_about_thirty_seconds_without_comments():
    assert not any(line.lstrip().startswith("#") for line in TAPE.splitlines())
    seconds = sum(float(m) for m in re.findall(r"^Sleep ([\d.]+)s", TAPE, re.M))
    loop = re.search(r"for i in ([\d ]+); do show; sleep ([\d.]+)", TAPE)
    seconds += len(loop.group(1).split()) * float(loop.group(2))
    assert 20 <= seconds <= 40


def git(cwd: Path, *args: str) -> str:
    prefix = ["--git-dir", str(cwd)] if cwd.name.endswith(".git") else []
    return subprocess.run(  # noqa: S603
        [GIT, *prefix, *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(remote), str(work))
    git(work, "config", "user.email", "t@example.com")
    git(work, "config", "user.name", "t")
    (work / "README").write_text("main\n")
    git(work, "add", "README")
    git(work, "commit", "-qm", "init")
    git(work, "branch", "-M", "main")
    git(work, "push", "-q", "origin", "main")
    return work, remote


def publish(work: Path, gif: Path, day: str, keep: int = 12) -> None:
    subprocess.run(  # noqa: S603
        [BASH, str(PUBLISH), str(gif), day],
        cwd=work,
        check=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "KEEP": str(keep), "HOME": str(work)},
    )


def remote_gifs(remote: Path) -> list[str]:
    out = git(remote, "ls-tree", "--name-only", "agent-data", "progress/")
    return [Path(p).name for p in out.split()]


def test_first_publish_creates_agent_data_branch_with_only_the_gif(repo, tmp_path):
    work, remote = repo
    gif = tmp_path / "p.gif"
    gif.write_bytes(b"GIF89a-1")
    publish(work, gif, "2026-11-29")
    assert remote_gifs(remote) == ["2026-11-29.gif"]
    assert git(remote, "ls-tree", "--name-only", "agent-data").split() == ["progress"]


def test_keeps_only_the_newest_twelve(repo, tmp_path):
    work, remote = repo
    gif = tmp_path / "p.gif"
    for week in range(14):
        gif.write_bytes(f"GIF89a-{week}".encode())
        publish(work, gif, f"2026-{(week // 4) + 1:02d}-{(week % 4) * 7 + 1:02d}")
    names = remote_gifs(remote)
    assert len(names) == 12
    assert names == sorted(names)
    assert "2026-01-01.gif" not in names
    assert "2026-01-08.gif" not in names
    assert "2026-04-08.gif" in names


def test_publish_keeps_existing_metrics_branch_content(repo, tmp_path):
    work, remote = repo
    git(work, "checkout", "-q", "--orphan", "agent-data")
    git(work, "rm", "-rfq", ".")
    (work / "metrics.jsonl").write_text("{}\n")
    git(work, "add", "metrics.jsonl")
    git(work, "commit", "-qm", "metrics")
    git(work, "push", "-q", "origin", "agent-data")
    git(work, "checkout", "-q", "main")
    gif = tmp_path / "p.gif"
    gif.write_bytes(b"GIF89a")
    publish(work, gif, "2026-11-29")
    assert sorted(git(remote, "ls-tree", "--name-only", "agent-data").split()) == [
        "metrics.jsonl",
        "progress",
    ]


def test_publish_requires_both_arguments():
    result = subprocess.run([BASH, str(PUBLISH)], capture_output=True, text=True)  # noqa: S603
    assert result.returncode != 0


def test_same_day_republish_overwrites_instead_of_failing(repo, tmp_path):
    work, remote = repo
    gif = tmp_path / "p.gif"
    gif.write_bytes(b"one")
    publish(work, gif, "2026-11-29")
    gif.write_bytes(b"three")
    publish(work, gif, "2026-11-29")
    assert remote_gifs(remote) == ["2026-11-29.gif"]
    assert git(remote, "show", "agent-data:progress/2026-11-29.gif") == "three"


def test_fewer_than_keep_prunes_nothing(repo, tmp_path):
    work, remote = repo
    gif = tmp_path / "p.gif"
    gif.write_bytes(b"x")
    for day in ("2026-11-01", "2026-11-08", "2026-11-15"):
        publish(work, gif, day)
    assert len(remote_gifs(remote)) == 3


def test_missing_gif_fails_without_pushing(repo, tmp_path):
    work, remote = repo
    result = subprocess.run(  # noqa: S603
        [BASH, str(PUBLISH), str(tmp_path / "none.gif"), "2026-11-29"],
        cwd=work,
        capture_output=True,
    )
    assert result.returncode != 0
    assert "agent-data" not in git(remote, "branch", "--list")
