import argparse
import glob
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_agent_tokens():
    spec = importlib.util.spec_from_file_location("agent_tokens", HERE / "agent-tokens.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def current_lead_session(tokens, pattern):
    for path in sorted(glob.glob(pattern), key=tokens.modified, reverse=True):
        try:
            info = tokens.session_usage(path)
        except OSError:
            continue
        if info["tokens"] and tokens.has_role(info, tokens.LEAD_MARKER):
            return {key: info[key] for key in ("session_id", "title", "tokens")}
    return None


def main():
    tokens = load_agent_tokens()
    parser = argparse.ArgumentParser()
    parser.add_argument("--glob", default=tokens.LEAD_GLOB)
    session = current_lead_session(tokens, parser.parse_args().glob)
    if session:
        sys.stdout.write(json.dumps(session) + "\n")


if __name__ == "__main__":
    main()
