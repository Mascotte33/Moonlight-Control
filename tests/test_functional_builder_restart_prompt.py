import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agents" / "start-builder.ps1"
PWSH = shutil.which("pwsh")
BASH = shutil.which("bash")
ISSUE = 13


def prompt_template():
    match = re.search(r'^\$prompt = "(.*)"$', SCRIPT.read_text(), re.MULTILINE)
    assert match, "start-builder.ps1 must define $prompt on one line"
    return match.group(1)


def rendered_prompt(issue=ISSUE):
    return prompt_template().replace("$Issue", str(issue))


def test_restart_prompt_points_at_both_verdict_comments():
    prompt = prompt_template()
    assert "REVIEW" in prompt
    assert "FUNCTIONAL-TEST" in prompt
    assert "gh pr view --comments" in prompt


def test_restart_prompt_points_at_failed_ci_log():
    assert "gh run view --log-failed" in prompt_template()


def test_restart_prompt_limits_fix_to_reported_findings():
    prompt = prompt_template()
    assert "fix every finding" in prompt
    assert "nothing else" in prompt


def test_first_run_instructions_still_present():
    prompt = prompt_template()
    for phrase in (
        "Implement issue #$Issue",
        "rebase it on origin/main",
        "verify/features/",
        "verify/scripts/mlc-verify",
        "mark the PR ready and stop",
        "Do not wait for CI or reviews",
    ):
        assert phrase in prompt, phrase


def test_verdict_markers_match_what_the_gates_emit():
    review = (ROOT / ".github" / "workflows" / "review.yml").read_text()
    tester = (ROOT / ".claude" / "skills" / "functional-test" / "SKILL.md").read_text()
    lead = (ROOT / ".claude" / "agents" / "lead.md").read_text()
    assert "REVIEW: CHANGES-REQUESTED" in review
    assert "FUNCTIONAL-TEST: FAIL" in tester
    assert "FAIL or CHANGES-REQUESTED verdict" in lead


def test_prompt_survives_powershell_wsl_and_bash_quoting():
    prompt = rendered_prompt()
    for char in ("'", '"', "`", "\\"):
        assert char not in prompt, f"{char!r} breaks the '$prompt' / \"$cmd\" quoting"
    assert "$" not in prompt


def test_builder_allowlist_lets_it_read_comments_and_ci_logs():
    tools = re.search(r'^\$tools = "(.*)"$', SCRIPT.read_text(), re.MULTILINE).group(1)
    assert "'Bash(gh *)'" in tools


def test_script_never_touches_live_mode_or_binds_all_interfaces():
    text = SCRIPT.read_text()
    assert "live_mode" not in text
    assert ".".join(["0"] * 4) not in text


def fake_bin(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(
        '#!/bin/sh\nif [ "$1" = worktree ] && [ "$2" = add ]; then mkdir -p "$5"; fi\nexit 0\n'
    )
    (bin_dir / "claude").write_text(
        "#!/usr/bin/env python3\nimport json, os, sys\n"
        "open(os.environ['ARGV_OUT'], 'w').write(json.dumps(sys.argv[1:]))\n"
    )
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    return bin_dir


def run_start_builder(tmp_path, labels):
    captured = tmp_path / "args.json"
    wrapper = tmp_path / "wrapper.ps1"
    gh_json = json.dumps({"labels": [{"name": name} for name in labels]})
    wrapper.write_text(
        f"function gh {{ '{gh_json}' }}\n"
        "function Start-Process { param($FilePath, $ArgumentList, $WindowStyle)\n"
        "  @{file=$FilePath; args=$ArgumentList; style=$WindowStyle} | ConvertTo-Json |\n"
        f"  Set-Content '{captured}' }}\n"
        f"& '{SCRIPT}' -Issue {ISSUE}\n"
    )
    subprocess.run(  # noqa: S603 - fixed pwsh argv on our wrapper
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(wrapper)],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return json.loads(captured.read_text())


def windows_argv_unquote(arg):
    assert arg.startswith('"') and arg.endswith('"'), arg
    inner = arg[1:-1]
    assert '"' not in inner and "\\" not in inner, "wsl.exe would split or mangle the command"
    return inner


def run_bash_command(tmp_path, cmd):
    home = tmp_path / "home"
    (home / "moonlight-control").mkdir(parents=True)
    argv_out = tmp_path / "claude-argv.json"
    env = {
        "HOME": str(home),
        "PATH": f"{fake_bin(tmp_path)}:{os.environ['PATH']}",
        "ARGV_OUT": str(argv_out),
    }
    subprocess.run(  # noqa: S603 - the command start-builder.ps1 would hand to WSL
        [BASH, "-c", cmd], check=True, env=env, capture_output=True, text=True, timeout=60
    )
    return json.loads(argv_out.read_text()), home


def flag_value(argv, flag):
    return argv[argv.index(flag) + 1]


@pytest.mark.skipif(PWSH is None or BASH is None, reason="needs pwsh and bash to run the script")
@pytest.mark.parametrize(
    ("labels", "model"),
    [
        (["safety-critical", "agent-ready"], "claude-opus-5-5"),
        (["agent-ready"], "claude-sonnet-5-5"),
    ],
)
def test_restarted_builder_receives_the_full_prompt_end_to_end(tmp_path, labels, model):
    launched = run_start_builder(tmp_path, labels)
    assert launched["file"] == "wsl.exe"
    assert launched["style"] == "Hidden"
    assert launched["args"][:3] == ["-e", "bash", "-lc"]
    argv, home = run_bash_command(tmp_path, windows_argv_unquote(launched["args"][3]))
    assert flag_value(argv, "-p") == rendered_prompt()
    assert flag_value(argv, "--agent") == "builder"
    assert flag_value(argv, "--model") == model
    assert flag_value(argv, "--max-turns") == "60"
    assert flag_value(argv, "--permission-mode") == "acceptEdits"
    tools = argv[argv.index("--allowedTools") + 1 :]
    assert "Bash(gh *)" in tools
    assert "Bash(git *)" in tools
    log = (home / f"mlc-builder-{ISSUE}.log").read_text()
    assert re.match(r"START \d+\n", log)
