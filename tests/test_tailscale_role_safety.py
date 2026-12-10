import ipaddress
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from mlc.agent.bind import BindAddressError, allowed_bind_host

REPO = Path(__file__).resolve().parents[1]
ANSIBLE = REPO / "infra" / "ansible"
ROLE = ANSIBLE / "roles" / "tailscale"


def load(path: Path):
    return yaml.safe_load(path.read_text())


def tasks(name: str) -> list[dict]:
    return load(ROLE / "tasks" / name)


def flatten(task_list: list[dict]) -> list[dict]:
    found = []
    for task in task_list:
        found.append(task)
        for section in ("block", "rescue", "always"):
            found.extend(flatten(task.get(section, [])))
    return found


def join_block() -> dict:
    return next(t for t in tasks("join.yml") if "block" in t)


def agent_ip_regex() -> re.Pattern:
    assert_task = next(t for t in tasks("agent_bind.yml") if "ansible.builtin.assert" in t)
    condition = assert_task["ansible.builtin.assert"]["that"][0]
    return re.compile(re.search(r"regex\('(.+)'\)", condition).group(1))


def test_auth_key_comes_from_vault_with_no_literal_value():
    assert load(ANSIBLE / "group_vars" / "laptops" / "tailscale.yml") == {
        "tailscale_authkey": "{{ vault_tailscale_authkey | default('') }}",
        "tailscale_agent_token": "{{ vault_mlc_agent_token | default('') }}",
    }
    assert load(ROLE / "defaults" / "main.yml")["tailscale_authkey"] == ""
    assert load(ROLE / "defaults" / "main.yml")["tailscale_agent_token"] == ""
    assert load(ANSIBLE / "secrets" / "empty.yml")["vault_mlc_agent_token"] == ""


def test_no_tailscale_key_or_unencrypted_vault_is_tracked():
    tracked = subprocess.run(  # noqa: S603
        ["git", "ls-files"],  # noqa: S607
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    for name in tracked:
        path = REPO / name
        if not path.is_file() or name == "uv.lock":
            continue
        text = path.read_text(errors="ignore")
        assert not re.search(r"tskey-(auth|client|api)-[A-Za-z0-9]", text), name
        if "vault" in Path(name).name.lower() and path.suffix in {".yml", ".yaml"}:
            assert text.startswith("$ANSIBLE_VAULT;"), name


def test_auth_key_is_marked_secret_in_the_argument_spec():
    options = load(ROLE / "meta" / "argument_specs.yml")["argument_specs"]["main"]["options"]
    assert options["tailscale_authkey"]["no_log"] is True
    assert options["tailscale_agent_token"]["no_log"] is True


def test_auth_key_never_reaches_the_command_line():
    up = next(t for t in flatten(tasks("join.yml")) if t.get("name") == "Run tailscale up")
    argv = up["vars"]["tailscale_up_argv"]
    key_args = [a for a in argv if a.startswith("--auth-key")]
    assert key_args == ["--auth-key=file:{{ tailscale_authkey_file.path }}"]
    assert not any("tailscale_authkey }}" in str(a) for a in argv)


def test_every_task_that_renders_the_auth_key_hides_its_log():
    for task in flatten(tasks("join.yml")):
        body = yaml.safe_dump({k: v for k, v in task.items() if k not in ("block", "always")})
        if re.search(r"\{\{\s*tailscale_authkey\s*\}\}", body):
            assert task.get("no_log") is True, task["name"]


def test_key_file_is_private_and_always_removed():
    block = join_block()
    write = next(t for t in block["block"] if "ansible.builtin.copy" in t)
    assert write["ansible.builtin.copy"]["mode"] == "0600"
    removal = block["always"][0]["ansible.builtin.file"]
    assert removal["path"] == "{{ tailscale_authkey_file.path }}"
    assert removal["state"] == "absent"


def test_join_only_runs_when_the_node_is_not_already_running():
    assert (
        join_block()["when"]
        == '(tailscale_status_before.stdout | from_json).BackendState != "Running"'
    )


def test_role_refuses_untagged_joins_because_untagged_keys_expire():
    assert load(ROLE / "defaults" / "main.yml")["tailscale_tags"]
    first = tasks("main.yml")[0]["ansible.builtin.assert"]
    assert first["that"] == ["tailscale_tags | length > 0"]


def test_role_asserts_no_key_expiry_after_join():
    check = next(t for t in tasks("key_expiry.yml") if "ansible.builtin.assert" in t)
    that = check["ansible.builtin.assert"]["that"]
    assert "tailscale_self.KeyExpiry is not defined" in that
    assert "tailscale_tags is subset(tailscale_self.Tags | default([]))" in that


def test_role_runs_its_steps_in_safe_order():
    imported = [t["ansible.builtin.import_tasks"] for t in tasks("main.yml")[1:]]
    assert imported == ["install.yml", "join.yml", "key_expiry.yml", "agent_bind.yml"]


def test_apt_signing_key_is_checksum_pinned():
    sha = load(ROLE / "defaults" / "main.yml")["tailscale_apt_key_sha256"]
    assert re.fullmatch(r"[0-9a-f]{64}", sha)
    fetch = tasks("install.yml")[0]["ansible.builtin.get_url"]
    assert fetch["checksum"] == "sha256:{{ tailscale_apt_key_sha256 }}"
    assert fetch["url"].startswith("https://")


def test_agent_env_file_holds_only_the_checked_tailscale_ip_and_the_checked_token():
    write = next(t for t in tasks("agent_bind.yml") if "ansible.builtin.copy" in t)
    assert write["ansible.builtin.copy"]["content"] == (
        "MLC_BIND={{ tailscale_ip.stdout }}\nMLC_TOKEN={{ tailscale_agent_token }}\n"
    )
    names = [t["name"] for t in tasks("agent_bind.yml")]
    write_at = names.index("Bind the agent to the Tailscale IP only")
    assert names.index("Require an address in the Tailscale range 100.64.0.0/10") < write_at
    assert names.index("Require an agent token the agent accepts") < write_at


def test_agent_env_file_is_root_only_and_never_logged_or_diffed():
    write = next(t for t in tasks("agent_bind.yml") if "ansible.builtin.copy" in t)
    copy = write["ansible.builtin.copy"]
    assert (copy["owner"], copy["group"], copy["mode"]) == ("root", "root", "0600")
    assert write["no_log"] is True
    assert write["diff"] is False
    load_vault = next(t for t in tasks("agent_bind.yml") if "ansible.builtin.include_vars" in t)
    assert load_vault["no_log"] is True


@pytest.mark.parametrize("second_octet", range(256))
def test_role_ip_check_agrees_with_the_agent_bind_policy(second_octet):
    value = f"100.{second_octet}.7.9"
    in_tailnet = ipaddress.ip_address(value) in ipaddress.ip_network("100.64.0.0/10")
    assert bool(agent_ip_regex().match(value)) is in_tailnet
    if in_tailnet:
        assert allowed_bind_host(value) == value


@pytest.mark.parametrize(
    "value",
    ["0.0.0.0", "127.0.0.1", "192.168.1.10", "100.64.0.1\n0.0.0.0", "", "fd7a:115c:a1e0::1"],  # noqa: S104 refused inputs
)
def test_role_ip_check_rejects_anything_but_one_tailscale_ipv4(value):
    assert agent_ip_regex().match(value) is None


def test_written_bind_is_accepted_by_the_agent_and_wildcards_are_not():
    assert allowed_bind_host("100.101.102.103") == "100.101.102.103"
    with pytest.raises(BindAddressError):
        allowed_bind_host("0.0.0.0")  # noqa: S104 refused input


def test_playbook_targets_only_laptops():
    plays = load(ANSIBLE / "tailscale.yml")
    assert [p["hosts"] for p in plays] == ["laptops"]
    assert [r["role"] for r in plays[0]["roles"]] == ["tailscale"]


def test_ci_gates_lint_and_role_tests():
    ci = load(REPO / ".github" / "workflows" / "ci.yml")
    job = ci["jobs"]["ansible"]
    assert job["defaults"]["run"]["working-directory"] == "infra/ansible"
    runs = [s.get("run") for s in job["steps"]]
    assert "uv run ansible-lint" in runs
    assert "uv run pytest -q tests" in runs
    assert load(ANSIBLE / ".ansible-lint")["profile"] == "production"


def test_infra_never_turns_live_mode_on():
    for path in ANSIBLE.rglob("*"):
        if path.is_file() and ".collections" not in path.parts:
            assert "live_mode" not in path.read_text(errors="ignore"), path


def test_tailscale_up_gives_up_instead_of_blocking_forever():
    up = next(t for t in flatten(tasks("join.yml")) if t.get("name") == "Run tailscale up")
    assert "--timeout={{ tailscale_up_timeout }}" in up["vars"]["tailscale_up_argv"]
    assert load(ROLE / "defaults" / "main.yml")["tailscale_up_timeout"] == "60s"


def test_every_ci_job_has_a_short_timeout():
    jobs = load(REPO / ".github" / "workflows" / "ci.yml")["jobs"]
    assert all(0 < job["timeout-minutes"] <= 15 for job in jobs.values())
