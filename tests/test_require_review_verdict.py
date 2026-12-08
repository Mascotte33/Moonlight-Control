import pytest
import test_require_test_verdict as base

SCRIPT = base.SCRIPT.parent / "require-review-verdict.sh"
HEAD = base.HEAD


@pytest.fixture(autouse=True)
def review_script(monkeypatch):
    monkeypatch.setattr(base, "SCRIPT", SCRIPT)


@pytest.mark.parametrize("verdict", ["APPROVE", "CHANGES-REQUESTED"])
@pytest.mark.parametrize("outcome", ["check", "failure"])
def test_existing_review_for_head_posts_nothing(tmp_path, verdict, outcome):
    body = f"REVIEW: {verdict}\n<!-- reviewed-sha: {HEAD} -->"
    assert base.run(tmp_path, [body], outcome) is None


@pytest.mark.parametrize(
    "comments",
    [
        [],
        [f"REVIEW: APPROVE\n<!-- reviewed-sha: {'1' * 40} -->"],
        [("Mascotte33", f"REVIEW: APPROVE\n<!-- reviewed-sha: {HEAD} -->")],
        [f"> REVIEW: APPROVE <!-- reviewed-sha: {HEAD} -->"],
    ],
    ids=["none", "other-head", "untrusted", "quoted"],
)
def test_check_mode_reports_missing_and_posts_nothing(tmp_path, monkeypatch, comments):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert base.run(tmp_path, comments, "check") is None
    assert out.read_text() == "missing=true\n"


@pytest.mark.parametrize("outcome", ["failure", "success"])
def test_second_miss_posts_infra_fallback(tmp_path, outcome):
    body = base.run(tmp_path, [], outcome)
    assert body.startswith("REVIEW: INFRA")
    assert "CHANGES-REQUESTED" not in body
    assert outcome in body
    assert f"reviewer-fallback-sha: {HEAD}" in body
    assert f"reviewed-sha: {HEAD}" not in body


def test_earlier_infra_for_head_still_counts_as_missing(tmp_path, monkeypatch):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    body = f"REVIEW: INFRA\n<!-- reviewed-sha: {HEAD} -->"
    assert base.run(tmp_path, [body], "check") is None
    assert out.read_text() == "missing=true\n"
