from test_pr_metrics import INFO, pr_metrics, run


def test_skipped_run_between_real_runs_is_ignored():
    runs = [run("CI", "failure", "1"), run("CI", "skipped", "2"), run("CI", "success", "3")]
    row = pr_metrics.summarize(INFO, runs, [])
    assert row["first_pass_ci"] is False
    assert row["fix_rounds"] == 1


def test_only_skipped_runs_is_not_first_pass_and_no_fix_rounds():
    row = pr_metrics.summarize(INFO, [run("CI", "skipped", "1")], [])
    assert row["first_pass_ci"] is False
    assert row["fix_rounds"] == 0


def test_skipped_runs_of_other_workflows_still_count_as_agent_runs():
    runs = [run("CI", "success", "1"), run("Independent review", "skipped", "2")]
    assert pr_metrics.summarize(INFO, runs, [])["agent_runs"] == 1


def test_many_skipped_drafts_do_not_trigger_retro():
    runs = [run("CI", "skipped", str(i)) for i in range(5)] + [run("CI", "success", "9")]
    assert pr_metrics.summarize(INFO, runs, [])["needs_retro"] is False
