#!/usr/bin/python3 -I
import errno
import fcntl
import os
import select
import sys
import termios
import time
import tty

RELEASE_ALL = b"X\n"
TIMEOUT_S = 2.0
MISSING, BUSY, NO_ACK = 2, 3, 4


def fail(code: int, port: str, reason: str) -> int:
    print(f"moonlight-release-inputs: {port}: {reason}; inputs NOT released", file=sys.stderr)
    return code


def open_port(port: str) -> int:
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise OSError(errno.EBUSY, "locked by another process") from None
    return fd


def configure(fd: int) -> None:
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    # The Leonardo bootloader resets on a 1200 baud open/close; pin a safe speed.
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIFLUSH)


def exchange(fd: int, deadline: float) -> bytes | None:
    pending = RELEASE_ALL
    while pending:
        if not select.select([], [fd], [], max(0.0, deadline - time.monotonic()))[1]:
            return None
        pending = pending[os.write(fd, pending) :]
    reply = b""
    while b"\n" not in reply:
        if not select.select([fd], [], [], max(0.0, deadline - time.monotonic()))[0]:
            return None
        chunk = os.read(fd, 64)
        if not chunk:
            return None
        reply += chunk
    return reply.split(b"\n", 1)[0].strip()


def release(port: str, timeout: float = TIMEOUT_S) -> int:
    deadline = time.monotonic() + timeout
    try:
        fd = open_port(port)
    except FileNotFoundError:
        return fail(MISSING, port, "missing")
    except OSError as error:
        if error.errno == errno.EBUSY:
            return fail(BUSY, port, "busy")
        return fail(MISSING, port, f"cannot open ({error.strerror})")
    try:
        if not os.isatty(fd):
            return fail(MISSING, port, "not a serial port")
        configure(fd)
        reply = exchange(fd, deadline)
    except OSError as error:
        return fail(NO_ACK, port, f"write or read failed ({error.strerror})")
    finally:
        os.close(fd)
    if reply is None:
        return fail(NO_ACK, port, f"no reply within {timeout:g} s")
    if reply != b"OK":
        return fail(NO_ACK, port, f"replied {reply.decode(errors='replace')!r}")
    print(f"moonlight-release-inputs: {port}: released all inputs")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: moonlight-release-inputs <port>", file=sys.stderr)
        return MISSING
    return release(argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
