import signal
import sys

_received: list[int] = []


def _record(signum: int, frame: object) -> None:
    _received.append(signum)


def terminated_early() -> bool:
    return bool(_received)


def run() -> None:
    signal.signal(signal.SIGTERM, _record)
    if hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
    from mlc.conformance.cli import main  # noqa: PLC0415 - handler must exist before zmq loads

    sys.exit(main())
