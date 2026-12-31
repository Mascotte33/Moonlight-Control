from __future__ import annotations

import logging
import traceback
from urllib.parse import quote

log = logging.getLogger(__name__)

Failure = tuple[type[BaseException], frozenset[tuple[str, int | None]]]


def failure_of(exc: BaseException) -> Failure:
    frames = traceback.walk_tb(exc.__traceback__)
    return type(exc), frozenset((frame.f_code.co_filename, line) for frame, line in frames)


class PollErrorLog:
    def __init__(self, secret: str) -> None:
        forms = {secret, repr(secret)[1:-1], quote(secret, safe="")}
        self.secret_forms = sorted(forms, key=len, reverse=True)
        self.logged: dict[str, set[Failure]] = {}

    def failed(self, worker: str, exc: BaseException) -> None:
        logged = self.logged.setdefault(worker, set())
        failure = failure_of(exc)
        if failure in logged:
            return
        logged.add(failure)
        cause = "".join(traceback.format_exception(exc)).rstrip()
        for form in self.secret_forms:
            cause = cause.replace(form, "[agent token]")
        log.warning("worker %s: poll failed with %s\n%s", worker, type(exc).__name__, cause)

    def recovered(self, worker: str) -> None:
        self.logged.pop(worker, None)
