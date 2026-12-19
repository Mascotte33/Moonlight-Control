#!/usr/bin/python3 -I
import argparse
import errno
import fcntl
import glob
import math
import os
import select
import shlex
import signal
import subprocess
import sys
import termios
import time
import tty

NAME = "moonlight-firmware-flash"
SERVICE = "moonlight-bot"
REFUSED_MISSING, REFUSED_BUSY, REFUSED_NO_ACK = 2, 3, 4
NO_BOOTLOADER, FLASH_FAILED, NO_PORT, NO_PONG = 5, 6, 7, 8
REFUSED_BOT_RUNNING, BOT_NOT_STARTED = 9, 10
STOPPED_STATES = {"inactive", "failed"}
RUNNING_STATES = {"active", "activating", "reloading"}
POLL_S = 0.05
PING_S = 1.0
AVRDUDE_S = 120
SYSTEMCTL_S = 60


def refuse(code: int, reason: str) -> int:
    print(f"{NAME}: refused: {reason}; nothing flashed", file=sys.stderr)
    return code


def not_verified(code: int, reason: str) -> int:
    print(f"{NAME}: {reason}; firmware NOT verified; {SERVICE} left stopped", file=sys.stderr)
    return code


def open_port(port: str) -> int:
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise OSError(errno.EBUSY, "locked by another process") from None
    if not os.isatty(fd):
        os.close(fd)
        raise OSError(errno.ENOTTY, "not a serial port")
    return fd


def port_problem(port: str) -> tuple[int, str] | None:
    try:
        os.close(open_port(port))
    except FileNotFoundError:
        return REFUSED_MISSING, f"{port} is missing"
    except OSError as error:
        if error.errno == errno.EBUSY:
            return REFUSED_BUSY, f"{port} is busy (flock held)"
        return REFUSED_MISSING, f"{port}: {error.strerror}"
    return None


def set_speed(fd: int, speed: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[2] |= termios.HUPCL
    attrs[4] = attrs[5] = speed
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def exchange(fd: int, line: bytes, timeout: float) -> bytes | None:
    deadline = time.monotonic() + timeout
    termios.tcflush(fd, termios.TCIFLUSH)
    pending = line + b"\n"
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


def systemctl(command: list[str], *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(  # noqa: S603 - argv from the operator's --systemctl, no shell
            [*command, *args, SERVICE],
            capture_output=True,
            text=True,
            timeout=SYSTEMCTL_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def was_active(command: list[str]) -> bool:
    state = systemctl(command, "is-active")
    return state is not None and state.stdout.strip() in RUNNING_STATES


def stop_bot(command: list[str]) -> str | None:
    stopped = systemctl(command, "stop")
    if stopped is None or stopped.returncode != 0:
        return "systemctl stop failed"
    state = systemctl(command, "is-active")
    current = state.stdout.strip() if state else "unknown"
    if current not in STOPPED_STATES:
        return f"it is still {current or 'unknown'}"
    return None


def release_and_touch(port: str, reply_timeout: float) -> int:
    try:
        fd = open_port(port)
    except OSError as error:
        return refuse(REFUSED_BUSY, f"{port} became unavailable after the stop ({error.strerror})")
    try:
        tty.setraw(fd)
        set_speed(fd, termios.B115200)
        reply = exchange(fd, b"X", reply_timeout)
        if reply != b"OK":
            return refuse(
                REFUSED_NO_ACK, f"{port} answered {reply!r} to X, not OK; {SERVICE} left stopped"
            )
        # The Leonardo resets into its Caterina bootloader when the port is closed at 1200 baud.
        set_speed(fd, termios.B1200)
    except (OSError, termios.error) as error:
        return refuse(REFUSED_NO_ACK, f"{port}: {error}; {SERVICE} left stopped")
    finally:
        os.close(fd)
    return 0


def find_bootloader(pattern: str, before: set[str], timeout: float) -> str | None:
    gone: set[str] = set()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        now = set(glob.glob(pattern))
        gone |= before - now
        fresh = sorted((now - before) | (now & gone))
        if fresh:
            return fresh[0]
        time.sleep(POLL_S)
    return None


def flash(avrdude: str, bootloader: str, hex_path: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed argv, paths come from the operator
        [
            avrdude,
            "-p",
            "atmega32u4",
            "-c",
            "avr109",
            "-P",
            bootloader,
            "-b",
            "57600",
            "-D",
            "-U",
            f"flash:w:{hex_path}:i",
        ],
        capture_output=True,
        text=True,
        timeout=AVRDUDE_S,
        check=False,
    )


def ping(port: str) -> bytes | None:
    fd = open_port(port)
    try:
        tty.setraw(fd)
        set_speed(fd, termios.B115200)
        return exchange(fd, b"P", PING_S)
    finally:
        os.close(fd)


def wait_for_pong(port: str, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    seen, last = False, None
    while time.monotonic() < deadline:
        if os.path.exists(port):
            seen = True
            try:
                last = ping(port)
            except (OSError, termios.error) as error:
                last = str(error).encode()
            if last == b"PONG":
                return 0
        time.sleep(POLL_S)
    if not seen:
        return not_verified(NO_PORT, f"{port} did not come back within {timeout:g} s")
    return not_verified(NO_PONG, f"{port} came back but answered {last!r} to P, not PONG")


def run(args: argparse.Namespace) -> int:
    command = shlex.split(args.systemctl)
    if not os.path.isfile(args.hex):
        return refuse(REFUSED_MISSING, f"{args.hex} is missing")
    problem = port_problem(args.port)
    if problem:
        return refuse(*problem)
    restart = was_active(command)
    not_stopped = stop_bot(command)
    if not_stopped:
        return refuse(REFUSED_BOT_RUNNING, f"{SERVICE} did not stop ({not_stopped})")
    before = set(glob.glob(args.bootloader_glob))
    refused = release_and_touch(args.port, args.reply_timeout)
    if refused:
        return refused
    bootloader = find_bootloader(args.bootloader_glob, before, args.bootloader_timeout)
    if bootloader is None:
        return not_verified(
            NO_BOOTLOADER, f"no bootloader port within {args.bootloader_timeout:g} s"
        )
    try:
        done = flash(args.avrdude, bootloader, args.hex)
    except (OSError, subprocess.TimeoutExpired) as error:
        return not_verified(FLASH_FAILED, f"avrdude did not run ({error})")
    if done.returncode != 0:
        print((done.stdout + done.stderr)[-2000:], file=sys.stderr)
        return not_verified(FLASH_FAILED, f"avrdude exited {done.returncode}")
    verified = wait_for_pong(args.port, args.return_timeout)
    if verified:
        return verified
    print(f"{NAME}: flashed {args.hex} through {bootloader}; {args.port} answered PONG")
    if not restart:
        print(f"{NAME}: {SERVICE} was not running before the flash; left stopped")
        return 0
    started = systemctl(command, "start")
    if started is None or started.returncode != 0:
        print(f"{NAME}: firmware verified but {SERVICE} did not start", file=sys.stderr)
        return BOT_NOT_STARTED
    print(f"{NAME}: {SERVICE} started")
    return 0


def seconds(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} must be a finite number above 0")
    return value


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=NAME)
    parser.add_argument("--hex", required=True)
    parser.add_argument("--port", default="/dev/moonlight-arduino")
    parser.add_argument("--systemctl", default="systemctl --user")
    parser.add_argument("--avrdude", default="avrdude")
    parser.add_argument("--bootloader-glob", default="/dev/ttyACM*")
    parser.add_argument("--bootloader-timeout", type=seconds, default=8.0)
    parser.add_argument("--return-timeout", type=seconds, default=20.0)
    parser.add_argument("--reply-timeout", type=seconds, default=2.0)
    return parser.parse_args(argv)


def on_term(signum: int, frame: object) -> None:
    sys.exit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, on_term)
    sys.exit(run(parse(sys.argv[1:])))
