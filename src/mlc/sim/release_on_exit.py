from __future__ import annotations

import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from mlc.hil.sigterm import TerminatedError, sigterm_raises

EXIT_SIGTERM = 143
EXIT_SIGINT = 130


@contextmanager
def release_on_exit(release: Callable[[], str | None]) -> Iterator[None]:
    try:
        with sigterm_raises():
            try:
                yield
            finally:
                previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                try:
                    failure = release()
                    if failure:
                        print(failure, file=sys.stderr, flush=True)
                finally:
                    signal.signal(signal.SIGINT, previous)
    except TerminatedError:
        raise SystemExit(EXIT_SIGTERM) from None
    except KeyboardInterrupt:
        raise SystemExit(EXIT_SIGINT) from None
