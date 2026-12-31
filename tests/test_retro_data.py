import pytest
from test_functional_retro_data_484 import run_workflow, seeded
from test_retro_data_push import Repo, row

SKIPPED = "::warning::origin/agent-data is absent, skipping the catch-up"


@pytest.mark.parametrize("seed", [None, row(1) + "\n"], ids=["no-branch", "fetch-fails"])
def test_no_catch_up_without_origin_agent_data(tmp_path, seed):
    repo = Repo(tmp_path, seed)
    if seed:
        (repo.origin / "refs" / "heads" / "agent-data").rename(tmp_path / "hidden")
    log = run_workflow(repo, "ok")
    assert SKIPPED in log
    assert repo.prs() == [7]


def test_a_stale_missing_file_is_not_pushed_when_the_catch_up_is_skipped(tmp_path):
    repo = Repo(tmp_path, None)
    (tmp_path / "runner").mkdir()
    (tmp_path / "runner" / "missing.jsonl").write_text(row(99) + "\n")
    run_workflow(repo, "ok")
    assert repo.prs() == [7]


def test_the_catch_up_runs_when_the_branch_was_fetched(tmp_path):
    repo = seeded(tmp_path)
    log = run_workflow(repo, "ok")
    assert SKIPPED not in log
    assert repo.prs() == [1, 7, 348]
