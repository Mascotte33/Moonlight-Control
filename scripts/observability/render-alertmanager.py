#!/usr/bin/env python3
import argparse
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import yaml

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "infra" / "observability" / "alertmanager.yml"
PLACEHOLDER = "${MLC_HUB_URL}"
WEBHOOK = f"{PLACEHOLDER}/api/alertmanager"
PLAIN_HTTP_HOSTS = ("hub-relay", "127.0.0.1")


class RenderError(Exception):
    pass


def inside_repo(path: Path) -> bool:
    return path.resolve().is_relative_to(REPO)


def hub_url(env: Mapping[str, str]) -> str:
    value = env.get("MLC_HUB_URL", "")
    try:
        parts = urlsplit(value)
        valid = (
            parts.hostname
            and (
                parts.scheme == "https"
                or (parts.scheme == "http" and parts.hostname in PLAIN_HTTP_HOSTS)
            )
            and parts.port != 0
            and not (parts.username or parts.password)
            and not re.search(r"[\s?#]", value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise RenderError(
            "MLC_HUB_URL must be the https URL of the hub, or http on hub-relay or 127.0.0.1"
        )
    return value.rstrip("/")


def secret_file(env: Mapping[str, str]) -> str | None:
    value = env.get("MLC_ALERTMANAGER_HUB_SECRET_FILE")
    if value is None:
        return None
    if not Path(value).is_absolute():
        raise RenderError("MLC_ALERTMANAGER_HUB_SECRET_FILE must be an absolute path")
    if inside_repo(Path(value)):
        raise RenderError("MLC_ALERTMANAGER_HUB_SECRET_FILE must be outside the repository")
    return value


def webhook_configs(config: object) -> list[dict]:
    if not isinstance(config, dict):
        raise RenderError("template must be a YAML mapping")
    receivers = config.get("receivers")
    found = [
        entry
        for receiver in (receivers if isinstance(receivers, list) else [])
        if isinstance(receiver, dict)
        for entry in receiver.get("webhook_configs") or []
        if isinstance(entry, dict)
    ]
    if not found:
        raise RenderError("template has no webhook_configs")
    return found


def authorization(entry: dict) -> dict:
    http_config = entry.get("http_config")
    found = http_config.get("authorization") if isinstance(http_config, dict) else None
    if not isinstance(found, dict):
        raise RenderError("template webhook has no http_config.authorization")
    return found


def render(template: str, env: Mapping[str, str]) -> str:
    try:
        config = yaml.safe_load(template)
    except yaml.YAMLError as error:
        raise RenderError(f"template is not valid YAML: {error}") from error
    url = hub_url(env)
    path = secret_file(env)
    for entry in webhook_configs(config):
        if entry.get("url") != WEBHOOK:
            raise RenderError(f"template url must be {WEBHOOK}")
        entry["url"] = WEBHOOK.replace(PLACEHOLDER, url)
        auth = authorization(entry)
        if "credentials" in auth:
            raise RenderError("template must not contain an inline secret")
        if path is not None:
            auth["credentials_file"] = path
        target = auth.get("credentials_file")
        if not isinstance(target, str) or not Path(target).is_absolute():
            raise RenderError("credentials_file must be an absolute path")
        if inside_repo(Path(target)):
            raise RenderError("credentials_file must be outside the repository")
    return yaml.safe_dump(config, sort_keys=False, width=1000)


def write_private(out: Path, text: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=".alertmanager-")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="render-alertmanager")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    args = parser.parse_args(argv)
    try:
        if inside_repo(args.out):
            raise RenderError("--out must be outside the repository")
        try:
            template = args.template.read_text()
        except OSError as exc:
            raise RenderError(f"cannot read template {args.template}: {exc.strerror}") from exc
        text = render(template, dict(os.environ))
    except RenderError as exc:
        print(f"render-alertmanager: {exc}", file=sys.stderr)
        return 2
    write_private(args.out, text)
    print(f"rendered {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
