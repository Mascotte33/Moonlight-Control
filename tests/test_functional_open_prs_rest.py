import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "agents" / "get-open-prs.ps1"
PWSH = shutil.which("pwsh")

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh not installed")

ROUTES = {
    "pulls?state=open": [
        {
            "number": 7,
            "title": "t",
            "head": {"ref": "claude/issue-7", "sha": "abc"},
            "draft": True,
            "labels": [{"name": "x", "id": 1}],
            "html_url": "u",
        }
    ],
    "pulls/7/commits": [[{"sha": "abc", "commit": {"committer": {"date": "d"}}, "author": None}]],
    "comments": [[{"body": "b", "created_at": "c"}]],
    "check-runs": {
        "check_runs": [
            {"name": "python", "conclusion": None, "check_suite": {"id": 11}},
            {"name": "record", "conclusion": "success", "check_suite": {"id": 12}},
        ]
    },
    "actions/runs": {
        "workflow_runs": [
            {"name": "CI", "check_suite_id": 11},
            {"name": "Progress GIF", "check_suite_id": 12},
        ]
    },
    "pulls/7": {"mergeable": None},
}


def run(tmp_path, fail=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "routes.json").write_text(json.dumps(ROUTES))
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\nimport json,sys,os\n"
        f"fail={fail!r}\nargs=' '.join(sys.argv[1:])\n"
        "if sys.argv[1]!='api' or 'graphql' in args: sys.exit(9)\n"
        "if fail and fail in args: sys.exit(1)\n"
        f"r=json.load(open({str(tmp_path / 'routes.json')!r}))\n"
        "for k in ['pulls?state=open','pulls/7/commits','comments','check-runs',\n"
        "          'actions/runs','pulls/7']:\n"
        "    if k in args:\n        print(json.dumps(r[k])); break\n"
    )
    gh.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path)}
    return subprocess.run(  # noqa: S603 - fixed pwsh argv
        [PWSH, "-NoProfile", "-File", str(SCRIPT)], capture_output=True, text=True, env=env
    )


def test_unknown_mergeable_and_pending_check_keep_gh_pr_list_shape(tmp_path):
    p = run(tmp_path)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out[0]["mergeable"] == "UNKNOWN"
    assert out[0]["isDraft"] is True
    assert out[0]["statusCheckRollup"][0]["conclusion"] == ""
    assert out[0]["commits"][0]["authors"][0]["login"] == ""


def test_each_check_names_the_workflow_it_belongs_to(tmp_path):
    p = run(tmp_path)
    assert p.returncode == 0, p.stderr
    checks = json.loads(p.stdout)[0]["statusCheckRollup"]
    assert [(c["name"], c["workflowName"]) for c in checks] == [
        ("python", "CI"),
        ("record", "Progress GIF"),
    ]


@pytest.mark.parametrize(
    "fail", ["check-runs", "actions/runs", "commits", "comments", "per_page=20"]
)
def test_any_rest_failure_exits_nonzero_without_output(tmp_path, fail):
    p = run(tmp_path, fail)
    assert p.returncode == 1
    assert p.stdout.strip() == ""
