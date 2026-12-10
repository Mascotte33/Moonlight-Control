import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import quote, quote_plus

import pytest

from mlc.agent.alert_sender import TelegramSender
from mlc.agent.alert_watcher import AlertDispatcher

TOKEN = "123456:RD-SECRET/token+value"  # noqa: S105 - fake token with characters that percent-encode
ENCODED_FORMS = list(dict.fromkeys([quote(TOKEN, safe=""), quote(TOKEN), quote_plus(TOKEN)]))


def serve(handler):
    handler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


class Target(BaseHTTPRequestHandler):
    def do_POST(self):
        type(self).requests.append(self.path)
        self.send_response(200)
        self.end_headers()

    do_GET = do_POST

    def log_message(self, *args):
        pass


def redirector(code, location, reason=None):
    class Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            type(self).requests.append(self.path)
            self.send_response(code, reason)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return Redirect


@pytest.fixture
def target():
    server, url = serve(Target)
    yield url, Target
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirect_is_refused_and_never_followed(target, code):
    target_url, target_handler = target
    handler = redirector(code, f"{target_url}/stolen")
    server, url = serve(handler)
    try:
        with pytest.raises(HTTPError) as err:
            TelegramSender(TOKEN, "42", url)("hello")
    finally:
        server.shutdown()
        server.server_close()
    assert err.value.code == code
    assert len(handler.requests) == 1
    assert target_handler.requests == []
    assert TOKEN not in str(err.value)
    assert all(form not in str(err.value) for form in ENCODED_FORMS)


def run(sender, caplog):
    dispatcher = AlertDispatcher(sender, TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("x")
        deadline = time.monotonic() + 5
        while "alert send failed" not in caplog.text and time.monotonic() < deadline:
            time.sleep(0.02)
        dispatcher.stop()
    return caplog.text


def test_refused_redirect_is_logged_by_type_without_token(target, caplog):
    target_url, target_handler = target
    handler = redirector(302, f"{target_url}/bot{quote(TOKEN, safe='')}/sendMessage")
    server, url = serve(handler)
    try:
        text = run(TelegramSender(TOKEN, "42", url), caplog)
    finally:
        server.shutdown()
        server.server_close()
    assert "alert send failed: HTTPError: HTTP Error 302" in text
    assert target_handler.requests == []
    assert "RD-SECRET" not in text


@pytest.mark.parametrize("form", ENCODED_FORMS)
def test_percent_encoded_token_in_error_text_is_redacted(caplog, form):
    def echo(text):
        raise OSError(f"upstream said {form} and {TOKEN}")

    text = run(echo, caplog)
    assert "alert send failed: OSError" in text
    assert "RD-SECRET" not in text
    assert "***" in text


@pytest.mark.parametrize("form", ENCODED_FORMS)
def test_token_echoed_in_redirect_reason_is_redacted(caplog, form):
    server, url = serve(redirector(302, "http://127.0.0.1:9/x", reason=f"go {form}"))
    try:
        text = run(TelegramSender(TOKEN, "42", url), caplog)
    finally:
        server.shutdown()
        server.server_close()
    assert "alert send failed: HTTPError" in text
    assert "RD-SECRET" not in text


@pytest.mark.parametrize(
    "form",
    [
        "123456%3aRD-SECRET%2ftoken%2bvalue",
        "123456%3ARD-SECRET%2ftoken%2Bvalue",
        "123456%3aRD-SECRET/token+value",
    ],
)
def test_percent_encoded_token_is_redacted_regardless_of_hex_case(caplog, form):
    def echo(text):
        raise OSError(f"upstream said {form}")

    text = run(echo, caplog)
    assert "alert send failed: OSError" in text
    assert "RD-SECRET" not in text
    assert "***" in text
