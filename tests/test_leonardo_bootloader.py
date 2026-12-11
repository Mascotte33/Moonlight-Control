import os
import pty
import termios

import pytest

from mlc.sim.leonardo_bootloader import BOOTLOADER_S, BootloaderTouch


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def board(tmp_path):
    master, slave = pty.openpty()
    clock = Clock()
    resets = []
    touch = BootloaderTouch(
        master, tmp_path / "ttyACM9", os.ttyname(slave), lambda: resets.append(1), clock
    )
    yield touch, slave, clock, resets
    os.close(master)
    os.close(slave)


def set_speed(fd: int, speed: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[4] = attrs[5] = speed
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def test_1200_baud_opens_the_bootloader_port_for_eight_seconds(board):
    touch, slave, clock, resets = board
    set_speed(slave, termios.B1200)
    touch.poll()
    assert touch.path.is_symlink()
    assert resets == [1]
    assert termios.tcgetattr(slave)[5] == termios.B115200
    clock.now = BOOTLOADER_S - 0.1
    touch.poll()
    assert touch.path.is_symlink()
    clock.now = BOOTLOADER_S
    touch.poll()
    assert not touch.path.exists()
    assert touch.touches == 1


def test_normal_speed_never_opens_the_bootloader(board):
    touch, slave, _, resets = board
    set_speed(slave, termios.B115200)
    for _ in range(3):
        touch.poll()
    assert not touch.path.exists()
    assert resets == []
