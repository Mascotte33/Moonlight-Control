import json
import os
import shutil
import subprocess
import tempfile

CAP = 0.8
TIMEOUT = 60
WINDOWS = ("five_hour", "seven_day")
LOGIN = "CLAUDE_CODE_OAUTH_TOKEN"
OTHER_LOGINS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "GH_TOKEN")
REQUEST = (
    *("claude", "-p", "ok", "--model", "claude-haiku-4-5", "--max-turns", "1", "--tools="),
    *("--setting-sources=", "--strict-mcp-config", "--system-prompt", "ok"),
    *("--no-session-persistence", "--output-format", "stream-json", "--verbose"),
)


def ask():
    env = {k: v for k, v in os.environ.items() if k not in OTHER_LOGINS}
    with tempfile.TemporaryDirectory() as empty:
        return subprocess.run(  # noqa: S603 - fixed arguments
            ["timeout", "-k", "5", str(TIMEOUT), *REQUEST],  # noqa: S607 - claude is on the PATH the action set
            cwd=empty,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        ).stdout.decode(errors="replace")


def last_limits(output):
    found = None
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and event.get("type") == "rate_limit_event":
            found = event.get("rate_limit_info")
    return found


def used(info, window):
    windows = info.get("unifiedWindows") if isinstance(info, dict) else None
    entry = windows.get(window) if isinstance(windows, dict) else None
    value = entry.get("utilization") if isinstance(entry, dict) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if value >= 0 else None


def decide(output):
    info = last_limits(output)
    values = [used(info, window) for window in WINDOWS]
    if None in values:
        return False, "its utilization cannot be read"
    if info.get("status") == "rejected":
        return False, "it is at its limit"
    text = ", ".join(f"{w} {v}" for w, v in zip(WINDOWS, values, strict=True))
    if max(values) >= CAP:
        return False, f"it is at or above {CAP} ({text})"
    return True, f"it is below {CAP} ({text})"


def main():
    if not os.environ.get(LOGIN):
        allowed, why = True, "no fallback secret is set, the main login is used again"
    elif not shutil.which("claude"):
        allowed, why = False, "the claude CLI is not installed, the second account was not checked"
    else:
        try:
            output = ask()
        except OSError:
            output = ""
        allowed, why = decide(output)
        why = f"second account: {why}"
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        out.write(f"allowed={str(allowed).lower()}\n")
    print(why if allowed else f"::warning title=Fallback login not used::{why}")


if __name__ == "__main__":
    main()
