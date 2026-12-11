import os
import pty
import select
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from fake_arduino import FirmwareEmulator  # noqa: E402 - path is given at run time inside the container
from leonardo_bootloader import BootloaderTouch  # noqa: E402 - same run-time path


def main(workdir: Path) -> None:
    master, slave = pty.openpty()
    link = workdir / "moonlight-arduino"
    link.unlink(missing_ok=True)
    link.symlink_to(os.ttyname(slave))
    log = workdir / "serial.log"
    log.write_text("")
    emulator = FirmwareEmulator()
    touch = BootloaderTouch(master, workdir / "ttyACM9", os.ttyname(slave), emulator.release_all)
    buf = b""
    while True:
        touch.poll()
        if not select.select([master], [], [], 0.05)[0]:
            continue
        buf += os.read(master, 1024)
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            line = raw.decode(errors="replace").strip("\r")
            with log.open("a") as out:
                out.write(line + "\n")
            os.write(master, (emulator.process_line(line) + "\r\n").encode())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
