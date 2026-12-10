import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import quote

import pytest

from mlc.agent.alert_sender import TelegramSender
from mlc.agent.alert_watcher import AlertDispatcher

TOKEN = "123456789:AAHfakeTokenXyz-_q"  # noqa: S105 - fake token in the real Telegram format
SECRET_PART = TOKEN.split(":", 1)[1]


def lower_hex(text):
    return re.sub(r"%[0-9A-F]{2}", lambda m: m.group().lower(), text)


def make_handler(code, location=None):
    class Handler(BaseHTTPRequestHandler):
        requests = []

        def do_POST(self):
            type(self).requests.append(self.path)
            self.send_response(code)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *args):
            pass

    return Handler


@pytest.fixture
def servers():
    started = []

    def start(handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in started:
        server.shutdown()
        server.server_close()


def wait_for(caplog, needle):
    deadline = time.monotonic() + 5
    while needle not in caplog.text and time.monotonic() < deadline:
        time.sleep(0.02)
    return caplog.text


@pytest.mark.parametrize(
    "form",
    [lower_hex(quote(TOKEN, safe="")), lower_hex(quote(TOKEN))],
    ids=["quote-safe-empty", "quote"],
)
def test_lowercase_hex_encoded_real_format_token_is_redacted(caplog, form):
    def echo(text):
        raise OSError(f"upstream said {form}")

    dispatcher = AlertDispatcher(echo, TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("x")
        text = wait_for(caplog, "alert send failed")
        dispatcher.stop()
    assert "alert send failed: OSError" in text
    assert SECRET_PART not in text, text


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_relative_redirect_to_same_host_is_not_followed(servers, code):
    handler = make_handler(code, location="/elsewhere")
    url = servers(handler)
    with pytest.raises(HTTPError) as err:
        TelegramSender(TOKEN, "42", url)("hello")
    assert err.value.code == code
    assert handler.requests == [f"/bot{TOKEN}/sendMessage"]


def test_dispatcher_keeps_sending_after_a_refused_redirect(servers, caplog):
    target = make_handler(200)
    target_url = servers(target)
    redirect = make_handler(302, location=f"{target_url}/bot{TOKEN}/sendMessage")
    redirect_url = servers(redirect)
    ok = make_handler(200)
    ok_url = servers(ok)
    senders = [TelegramSender(TOKEN, "42", redirect_url), TelegramSender(TOKEN, "42", ok_url)]
    dispatcher = AlertDispatcher(lambda text: senders.pop(0)(text), TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("first")
        dispatcher.submit("second")
        text = wait_for(caplog, "alert sent: second")
        dispatcher.stop()
    assert "alert send failed: HTTPError: HTTP Error 302" in text
    assert "alert sent: second" in text
    assert len(redirect.requests) == 1
    assert target.requests == []
    assert len(ok.requests) == 1
    assert SECRET_PART not in text


def dispatch_error(caplog, secret, message):
    def echo(text):
        raise OSError(message)

    dispatcher = AlertDispatcher(echo, secret)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("x")
        text = wait_for(caplog, "alert send failed")
        dispatcher.stop()
    return text


@pytest.mark.parametrize(
    "secret",
    ["12:a.b*c(d)[e]?f|g^h$", "12:sekrét-€-tok", "12:tok en"],
    ids=["regex-metachars", "multibyte-utf8", "space"],
)
def test_every_encoding_of_unusual_tokens_is_redacted(caplog, secret):
    encoded = quote(secret, safe="")
    forms = [secret, encoded, lower_hex(encoded), quote(secret).replace("%20", "+")]
    text = dispatch_error(caplog, secret, " | ".join(forms))
    assert text.count("***") == len(forms), text
    assert "tok" not in text.split("alert send failed")[1].replace("***", ""), text


def test_redaction_pattern_does_not_eat_lookalike_text(caplog):
    text = dispatch_error(caplog, "12:a.b", "values 12:axb and 12%3aa.b end")
    assert "12:axb" in text
    assert "values 12:axb and *** end" in text


def test_lowercase_hex_token_in_real_redirect_reason_is_redacted(servers, caplog):
    target = make_handler(200)
    target_url = servers(target)
    reason = lower_hex(quote(TOKEN, safe=""))

    class Redirect(BaseHTTPRequestHandler):
        requests = []

        def do_POST(self):
            type(self).requests.append(self.path)
            self.send_response(302, f"Moved {reason}")
            self.send_header("Location", f"{target_url}/bot{TOKEN}/sendMessage")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    url = servers(Redirect)
    dispatcher = AlertDispatcher(TelegramSender(TOKEN, "42", url), TOKEN)
    dispatcher.start()
    with caplog.at_level(logging.INFO, logger="mlc.agent.alerts"):
        dispatcher.submit("hello")
        text = wait_for(caplog, "alert send failed")
        dispatcher.stop()
    assert "alert send failed: HTTPError: HTTP Error 302: Moved ***" in text
    assert SECRET_PART not in text
    assert len(Redirect.requests) == 1
    assert target.requests == []
