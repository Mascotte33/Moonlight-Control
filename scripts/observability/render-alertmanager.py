#!/usr/bin/env python3
import argparse
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import yaml

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "infra" / "observability" / "alertmanager.yml"
PLACEHOLDER = "${MLC_TELEGRAM_CHAT_ID}"
CHAT_ID = re.compile(r"-?[1-9][0-9]{0,15}")


class RenderError(Exception):
    pass


def inside_repo(path: Path) -> bool:
    return path.resolve().is_relative_to(REPO)


def chat_id(env: dict) -> int:
    raw = env.get("MLC_TELEGRAM_CHAT_ID", "").strip()
    if not CHAT_ID.fullmatch(raw):
        raise RenderError("MLC_TELEGRAM_CHAT_ID must be a non-zero integer chat id")
    return int(raw)


def token_file(env: dict) -> str | None:
    raw = env.get("MLC_TELEGRAM_BOT_TOKEN_FILE", "")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        raise RenderError("MLC_TELEGRAM_BOT_TOKEN_FILE must be an absolute path")
    if inside_repo(path):
        raise RenderError("MLC_TELEGRAM_BOT_TOKEN_FILE must be outside the repository")
    return raw


def api_url(env: dict) -> str | None:
    raw = env.get("MLC_TELEGRAM_API", "")
    if not raw:
        return None
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RenderError("MLC_TELEGRAM_API must be an http(s) URL")
    return raw.rstrip("/")


def telegram_configs(config) -> list[dict]:
    if not isinstance(config, dict):
        raise RenderError("template must be a YAML mapping")
    found = [
        tg
        for receiver in config.get("receivers") or []
        if isinstance(receiver, dict)
        for tg in receiver.get("telegram_configs") or []
        if isinstance(tg, dict)
    ]
    if not found:
        raise RenderError("template has no telegram_configs")
    return found


def render(template: str, env: dict) -> str:
    try:
        config = yaml.safe_load(template)
    except yaml.YAMLError as exc:
        raise RenderError(f"template is not valid YAML: {exc}") from exc
    chat = chat_id(env)
    token_path = token_file(env)
    url = api_url(env)
    for tg in telegram_configs(config):
        if tg.get("chat_id") != PLACEHOLDER:
            raise RenderError(f"template chat_id must be {PLACEHOLDER}")
        if "bot_token" in tg:
            raise RenderError("template must use bot_token_file, never bot_token")
        tg["chat_id"] = chat
        if token_path:
            tg["bot_token_file"] = token_path
        if url:
            tg["api_url"] = url
        path = tg.get("bot_token_file")
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise RenderError("bot_token_file must be an absolute path")
        if inside_repo(Path(path)):
            raise RenderError("bot_token_file must be outside the repository")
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
