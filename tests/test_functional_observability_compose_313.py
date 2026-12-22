from __future__ import annotations

import copy
import re
import shutil

import pytest
import yaml
from test_observability_compose import (
    ADMIN_FLAGS,
    ENV_EXAMPLE,
    STACK,
    load,
    service,
    violations,
)

WORKFLOW = STACK.parents[1] / ".github" / "workflows" / "ci.yml"
INTERPOLATION = re.compile(r"\$\{([A-Z0-9_]+)")


@pytest.mark.parametrize("flag", ADMIN_FLAGS)
def test_check_fails_on_admin_flag_in_string_form_command(flag: str) -> None:
    assert violations(service(command=f"--config.file=/etc/prometheus/prometheus.yml {flag}"))


@pytest.mark.parametrize("flag", ADMIN_FLAGS)
def test_check_fails_on_admin_flag_in_entrypoint(flag: str) -> None:
    assert violations(service(entrypoint=["/bin/prometheus", flag]))


def test_check_fails_on_admin_flag_added_to_the_real_prometheus_as_a_string_command() -> None:
    compose = load()
    args = compose["services"]["prometheus"]["command"]
    compose["services"]["prometheus"]["command"] = " ".join([*args, "--web.enable-admin-api"])
    assert violations(compose)


@pytest.mark.parametrize(
    "url",
    [
        "http://admin:hunter2@127.0.0.1:3000/api/health",
        "https://mlc:s3cr3t@grafana:3000/",
    ],
)
def test_check_fails_on_literal_password_in_a_url(url: str) -> None:
    assert violations(service(healthcheck={"test": ["CMD", "wget", "-qO-", url]}))


def test_a_bad_port_on_the_last_service_and_last_port_is_reported() -> None:
    compose = load()
    last = list(compose["services"])[-1]
    compose["services"][last]["ports"].append("0.0.0.0:3001:3001")  # noqa: S104 - the refused bind under test
    found = violations(compose)
    assert any(item.startswith(f"{last}: port") for item in found), found


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        (lambda s: s["grafana"].update(network_mode="host"), "grafana: network_mode host"),
        (
            lambda s: s["alertmanager"].update(image="prom/alertmanager:v0.28.1"),
            "alertmanager: image",
        ),
        (
            lambda s: s["grafana"]["environment"].update(GF_SECURITY_ADMIN_PASSWORD="hunter2"),  # noqa: S106 - the refused literal under test
            "grafana: GF_SECURITY_ADMIN_PASSWORD holds a literal secret",
        ),
        (
            lambda s: s["prometheus"]["command"].append("--web.enable-lifecycle"),
            "prometheus: --web.enable-lifecycle enabled",
        ),
    ],
)
def test_each_rule_trips_on_a_mutation_of_the_real_compose_file(mutation, expected: str) -> None:
    compose = copy.deepcopy(load())
    mutation(compose["services"])
    assert any(item.startswith(expected) for item in violations(compose))


def test_secret_files_are_required_so_compose_refuses_without_them() -> None:
    for name, secret in load()["secrets"].items():
        assert re.fullmatch(r"\$\{[A-Z0-9_]+:\?[^}]+\}", secret["file"]), name


def test_env_example_sets_exactly_the_variables_compose_interpolates() -> None:
    used = set(INTERPOLATION.findall((STACK / "compose.yml").read_text()))
    example = {
        line.split("=", 1)[0]
        for line in ENV_EXAMPLE.read_text().splitlines()
        if line and not line.startswith("#")
    }
    assert used == example


def test_every_service_secret_is_declared_at_the_top_level() -> None:
    compose = load()
    declared = set(compose["secrets"])
    for name, svc in compose["services"].items():
        used = {s if isinstance(s, str) else s["source"] for s in svc.get("secrets") or []}
        assert used <= declared, name


def test_observability_ci_job_pins_actions_to_full_shas_and_uploads_nothing() -> None:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["observability-compose"]["steps"]
    uses = [step["uses"] for step in steps if "uses" in step]
    assert uses
    assert all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses
    assert not any("upload" in u for u in uses)


def test_ci_keeps_both_observability_jobs_after_the_rebase() -> None:
    names = re.findall(r"^  ([\w-]+):\s*$", WORKFLOW.read_text(), re.MULTILINE)
    assert len(names) == len(set(names)), names
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert "observability" in jobs
    assert "observability-compose" in jobs
    compose_runs = " ".join(str(s.get("run", "")) for s in jobs["observability-compose"]["steps"])
    assert "docker compose --env-file .env.example config -q" in compose_runs


def _planted_obs_tree(tmp_path, name: str, text: str):
    obs = tmp_path / "observability"
    shutil.copytree(STACK, obs)
    path = obs / name
    path.write_text(path.read_text() + text)
    return obs


PLANTED = "Zq7xK2mP" * 4


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("compose.yml", f"\nx-token: {PLANTED}\n"),
        ("compose.yml", f"\nx-file:\n  GF_X__FILE: {PLANTED}\n"),
        ("compose.yml", f"\nx-near-digest: img@sha256:{'a' * 64} {PLANTED}\n"),
        ("compose.yml", f"\nx-long-digest: img@sha256:{'a' * 96}\n"),
        (".env.example", f"MLC_OBS_AGENT_PLANTED={PLANTED}\n"),
        ("grafana/provisioning/datasources/prometheus.yml", f"    x-token: {PLANTED}\n"),
    ],
)
def test_scrape_token_scan_carve_out_still_catches_a_planted_token(
    tmp_path, monkeypatch, name: str, text: str
) -> None:
    import test_observability_scrape as scrape

    assert re.search(r"[A-Za-z0-9_\-]{32,}", PLANTED)
    monkeypatch.setattr(scrape, "OBS", _planted_obs_tree(tmp_path, name, text))
    with pytest.raises(AssertionError):
        scrape.test_no_token_like_value_under_observability()


def test_scrape_token_scan_passes_on_the_unmodified_copy(tmp_path, monkeypatch) -> None:
    import test_observability_scrape as scrape

    monkeypatch.setattr(scrape, "OBS", _planted_obs_tree(tmp_path, "compose.yml", ""))
    scrape.test_no_token_like_value_under_observability()
