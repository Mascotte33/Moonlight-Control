import signal
import sys

from mlc.conformance.early_term import _record


def run() -> None:
    signal.signal(signal.SIGTERM, _record)
    if hasattr(signal, "pthread_sigmask"):
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
    from mlc.conformance.cli import main  # noqa: PLC0415 - handler must exist before zmq loads

    sys.exit(main())
