import json
import re

import pytest
from fastapi.testclient import TestClient

from mlc.hub.app import create_app
from mlc.hub.phone_route import PHONE_DIR
from mlc.hub.poll import FleetPoller
from mlc.hub.targets import Worker

HUB_TOKEN = "h" * 32
PAGES = ["index.html", "worker.html"]


@pytest.fixture
def client():
    poller = FleetPoller([Worker("a", "http://127.0.0.1:1")], "a" * 32, 1.0)
    return TestClient(create_app(poller, hub_token=HUB_TOKEN))


def shell():
    source = (PHONE_DIR / "sw.js").read_text()
    return re.findall(r'^  "(/[^"]*)",$', source, re.MULTILINE)


def linked(page):
    refs = re.findall(r'(?:src|href)="([^"]+)"', (PHONE_DIR / page).read_text())
    return {f"/app/{ref.removeprefix('./')}" for ref in refs}


def test_every_shell_file_is_served_without_a_token(client):
    assert len(shell()) > 10
    for path in shell():
        assert client.get(path).status_code == 200, path
        assert client.head(path).status_code == 200, path


def test_the_shell_is_exactly_what_the_pages_load():
    own = {f"/app/{f.name}" for f in PHONE_DIR.iterdir()} - {"/app/sw.js"}
    assert set(shell()) == {"/app/"} | own | set().union(*(linked(page) for page in PAGES))


def test_the_shell_never_holds_state():
    assert not [path for path in shell() if not path.startswith("/app/") or "api" in path]


@pytest.mark.parametrize(
    "path", ["/", "/application", "/app.html", "/api/fleet", "/apps/", "/App/"]
)
def test_everything_else_still_needs_the_token(client, path):
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_only_reads_of_the_phone_files_are_public(client, method):
    assert client.request(method, "/app/").status_code == 401


@pytest.mark.parametrize(
    "path",
    ["/app/../auth.py", "/app/%2e%2e/auth.py", "/app/shared/%2e%2e/auth.py", "/app/..%2fauth.py"],
)
def test_the_mount_does_not_leak_source(client, path):
    assert client.get(path).status_code in (401, 404)


def test_the_manifest_makes_the_app_installable(client):
    manifest = client.get("/app/manifest.webmanifest").json()
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == manifest["scope"] == "/app/"
    for icon in manifest["icons"]:
        content = client.get(f"/app/{icon['src']}").content
        size = int.from_bytes(content[16:20]), int.from_bytes(content[20:24])
        assert "x".join(map(str, size)) == icon["sizes"]
    assert {icon["sizes"] for icon in manifest["icons"]} == {"192x192", "512x512"}


def test_the_early_estop_listener_blocks_the_page_and_comes_before_every_other_script():
    head, _ = (PHONE_DIR / "worker.html").read_text().split('<button id="estop"')
    scripts = re.findall(r"<script [^>]*>", head)
    assert scripts[0] == '<script src="shared/early_estop.js">'
    assert all(" defer>" in script for script in scripts[1:])


def test_no_page_offers_live_mode_or_resume():
    for page in PAGES:
        html = (PHONE_DIR / page).read_text()
        assert set(re.findall(r'<button id="([^"]+)"', html)) <= {
            "forget", "estop", "estop-retry", "pause", "stop", "control-retry",
            "screenshot-refresh", "logs-refresh", "alerts", "stop-all", "stop-retry",
        }  # fmt: skip
    sources = "".join(f.read_text() for f in PHONE_DIR.glob("*.js"))
    assert not re.search(r"set_live|innerHTML|resume", sources)
    json.loads((PHONE_DIR / "manifest.webmanifest").read_text())


CSP = (
    "default-src 'self'; img-src 'self' blob:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)


@pytest.mark.parametrize("page", PAGES)
def test_the_pages_keep_the_csp_and_need_nothing_it_blocks(page):
    html = (PHONE_DIR / page).read_text()
    assert f'<meta http-equiv="Content-Security-Policy" content="{CSP}">' in html
    assert not re.search(r"<style|\sstyle=|\son[a-z]+=|<script(?![^>]*\ssrc=)", html)
    assert not [path for path in linked(page) if "//" in path]


def test_the_phone_styles_load_nothing():
    assert not re.search(r"@import|@font-face|url\(", (PHONE_DIR / "phone.css").read_text())
