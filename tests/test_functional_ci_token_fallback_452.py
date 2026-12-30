import re

import pytest
from test_require_test_verdict import HEAD
from test_require_test_verdict import run as require_verdict
from workflow_steps import ROOT, steps

EXPRESSION = re.compile(r"\$\{\{ (.+?) \}\}")
EVIDENCE = "hashFiles('.verify-evidence/**')"
MAIN = "secrets.CLAUDE_CODE_OAUTH_TOKEN"
FALLBACK = "secrets.CLAUDE_CODE_OAUTH_TOKEN_FALLBACK"
RISK = "steps.gate.outputs.risk"


def operand(text, values):
    if compared := re.fullmatch(r"(.+) (==|!=) '(\w*)'", text):
        name, sign, wanted = compared.groups()
        return (values[name] == wanted) == (sign == "==")
    if quoted := re.fullmatch(r"'([^']*)'", text):
        return quoted[1]
    return int(text) if text.isdigit() else values[text]


def evaluate(expression, values):
    result = ""
    for alternative in expression.split(" || "):
        for part in alternative.split(" && "):
            result = operand(part, values)
            if not result:
                break
        if result:
            break
    return result


def render(text, values):
    def one(match):
        known = any(name in match[1] for name in values)
        return str(evaluate(match[1], values)) if known else match[0]

    return EXPRESSION.sub(one, text)


def attempts(name):
    first, retry = (s for s in steps(name) if "claude-code-action" in s.get("uses", ""))
    return first["with"], retry["with"]


def flag(args, name):
    return re.search(rf"{name} (\"[^\"]*\"|\S+)", args)[1]


@pytest.mark.parametrize("name", ["review", "functional-test"])
@pytest.mark.parametrize(("fallback", "second"), [("other", "other"), ("", "main")])
def test_token_each_attempt_signs_in_with(name, fallback, second):
    values = {FALLBACK: fallback, MAIN: "main"}
    used = [render(a["claude_code_oauth_token"], values) for a in attempts(name)]
    assert used == ["main", second]


@pytest.mark.parametrize("name", ["review", "functional-test"])
def test_tokens_reach_only_the_sign_in_input(name):
    for step in steps(name):
        inputs = {**step, "with": dict(step.get("with", {}))}
        inputs["with"].pop("claude_code_oauth_token", None)
        if step.get("id") == "usage":
            fallback = "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN_FALLBACK }}"
            assert inputs.pop("env") == {"CLAUDE_CODE_OAUTH_TOKEN": fallback}
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in str(inputs)


@pytest.mark.parametrize(
    ("evidence", "turns", "told", "not_told"),
    [
        ("", "80", "test the whole PR yourself", "Use the evidence already"),
        ("99c9eabd", "30", "Use the evidence already", "test the whole PR yourself"),
    ],
)
def test_second_tester_attempt_depends_on_the_evidence_left(evidence, turns, told, not_told):
    first, retry = attempts("functional-test")
    values = {EVIDENCE: evidence}
    assert flag(render(retry["claude_args"], values), "--max-turns") == turns
    prompt = render(retry["prompt"], values)
    assert told in prompt
    assert not_told not in prompt
    assert ".claude/skills/functional-test/SKILL.md" in prompt
    shared = first["prompt"][first["prompt"].index("Do not re-run the full test suite") :]
    assert prompt.endswith(shared)


def test_full_second_run_matches_the_first_attempt():
    values = {EVIDENCE: "", RISK: "high"}
    first, retry = (render(a["claude_args"], values) for a in attempts("functional-test"))
    assert retry == first


@pytest.mark.parametrize("name", ["review", "functional-test"])
@pytest.mark.parametrize("risk", ["high", "low"])
def test_fallback_account_keeps_the_model_for_the_risk(name, risk):
    values = {EVIDENCE: "", RISK: risk}
    first, retry = (flag(render(a["claude_args"], values), "--model") for a in attempts(name))
    assert first == retry
    assert first.startswith("claude-")


def test_condition_reads_the_folder_the_verify_script_writes():
    script = (ROOT / "verify" / "scripts" / "mlc-verify").read_text()
    folder = re.search(r'^EVIDENCE = REPO / "([^"]+)"$', script, re.M)[1]
    assert f"hashFiles('{folder}/**')" == EVIDENCE
    upload = next(s for s in steps("functional-test") if "upload-artifact" in s.get("uses", ""))
    assert upload["with"]["path"] == f"{folder}/"


RULE = re.compile(
    r"If a criterion or risk has no evidence and you cannot check it with a short command, "
    r"post `(FUNCTIONAL-TEST: \w+)`, never PASS\."
)


def test_only_the_short_attempt_is_told_how_to_treat_missing_evidence():
    first, retry = attempts("functional-test")
    assert RULE.search(render(retry["prompt"], {EVIDENCE: "99c9eabd"}))
    assert not RULE.search(render(retry["prompt"], {EVIDENCE: ""}))
    assert not RULE.search(first["prompt"])


def test_verdict_for_missing_evidence_ends_as_infra_with_a_rerun(tmp_path):
    _, retry = attempts("functional-test")
    line = RULE.search(render(retry["prompt"], {EVIDENCE: "99c9eabd"}))[1]
    posted = f"| criterion | not proven |\n\n{line}\n<!-- tested-sha: {HEAD} -->"
    body = require_verdict(tmp_path, [posted], "success")
    assert body.startswith("FUNCTIONAL-TEST: INFRA (")
    assert "postman reruns it once" in body
    assert f"<!-- tester-fallback-sha: {HEAD} -->" in body


FAILED = re.compile(r"If any check failed, post `(FUNCTIONAL-TEST: \w+)` instead\.")


def test_failed_check_overrides_the_missing_evidence_rule_only_in_the_short_attempt():
    first, retry = attempts("functional-test")
    short = render(retry["prompt"], {EVIDENCE: "99c9eabd"})
    assert FAILED.search(short).start() > RULE.search(short).end()
    assert not FAILED.search(render(retry["prompt"], {EVIDENCE: ""}))
    assert not FAILED.search(first["prompt"])


def test_verdict_for_a_failed_check_is_final_and_not_replaced_by_infra(tmp_path):
    _, retry = attempts("functional-test")
    line = FAILED.search(render(retry["prompt"], {EVIDENCE: "99c9eabd"}))[1]
    assert line == "FUNCTIONAL-TEST: FAIL"
    posted = f"| a | FAIL |\n| b | not proven |\n\n{line}\n<!-- tested-sha: {HEAD} -->"
    assert require_verdict(tmp_path, [posted], "success") is None
