import os
import socket
import sys
import time
from pathlib import Path


def notify(message: str) -> None:
    address = os.environ["NOTIFY_SOCKET"]
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(address)
        sock.sendall(message.encode())


def main(mode_file: Path) -> None:
    mode = mode_file.read_text().strip()
    notify("READY=1")
    if mode == "crash":
        mode_file.write_text("run")
        time.sleep(0.5)
        sys.exit(1)
    if mode == "crashloop":
        time.sleep(0.2)
        sys.exit(1)
    if mode == "hang":
        mode_file.write_text("run")
        while True:
            time.sleep(1)
    while True:
        notify("WATCHDOG=1")
        time.sleep(0.3)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
