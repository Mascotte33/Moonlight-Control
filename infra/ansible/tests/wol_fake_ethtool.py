#!/usr/bin/python3
import sys
from pathlib import Path

STATE = Path("/var/lib/mlc-fake-ethtool")


def read(path: Path, default: str) -> str:
    return path.read_text().strip() if path.exists() else default


def main(argv: list[str]) -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    if len(argv) == 4 and argv[0] == "-s" and argv[2] == "wol":
        nic, mode = argv[1], argv[3]
        supports = read(STATE / f"{nic}.supports", "pumbg")
        if any(m not in supports for m in mode):
            print(f"netlink error: cannot set wol {mode} on {nic}", file=sys.stderr)
            return 75
        (STATE / nic).write_text(mode)
        with (STATE / "calls").open("a") as calls:
            calls.write(f"-s {nic} wol {mode}\n")
        return 0
    if len(argv) == 1:
        nic = argv[0]
        print(f"Settings for {nic}:")
        print(f"\tSupports Wake-on: {read(STATE / f'{nic}.supports', 'pumbg')}")
        print(f"\tWake-on: {read(STATE / nic, 'd')}")
        print("\tLink detected: yes")
        return 0
    print(f"fake ethtool: unsupported arguments {argv}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
