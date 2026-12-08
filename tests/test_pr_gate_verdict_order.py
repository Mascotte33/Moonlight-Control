from test_pr_gate_functional import HEAD, run_gate


def test_newer_infra_on_the_same_head_hides_an_older_pass(tmp_path):
    comments = [
        f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->",
        f"FUNCTIONAL-TEST: INFRA\n<!-- tested-sha: {HEAD} -->",
    ]
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["tested"] == "false"


def test_newer_pass_on_the_same_head_replaces_an_older_infra(tmp_path):
    comments = [
        f"FUNCTIONAL-TEST: INFRA\n<!-- tested-sha: {HEAD} -->",
        f"FUNCTIONAL-TEST: PASS\n<!-- tested-sha: {HEAD} -->",
    ]
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["tested"] == "true"


def test_since_ignores_a_marker_with_a_longer_name(tmp_path):
    comments = [f"reviewed-sha: {'1' * 40}", f"not-reviewed-sha: {'2' * 40}"]
    assert run_gate(tmp_path, ["src/a.py"], comments=comments)["since"] == "1" * 40


def test_review_infra_on_the_head_runs_the_reviewer_again(tmp_path):
    comments = [f"REVIEW: INFRA\n<!-- reviewed-sha: {HEAD} -->"]
    got = run_gate(tmp_path, ["src/a.py"], comments=comments)
    assert (got["reviewed"], got["review_action"]) == ("false", "agent")
