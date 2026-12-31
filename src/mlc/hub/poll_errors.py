from __future__ import annotations

import logging
import re
import traceback
from urllib.parse import quote

log = logging.getLogger(__name__)

Failure = tuple[type[BaseException], frozenset[tuple[str, int | None]]]


def failure_of(exc: BaseException) -> Failure:
    frames = traceback.walk_tb(exc.__traceback__)
    return type(exc), frozenset((frame.f_code.co_filename, line) for frame, line in frames)


def masking_pattern(secret: str) -> re.Pattern[str]:
    forms = {secret, repr(secret)[1:-1], quote(secret, safe="")}
    longest_first = sorted(map(re.escape, forms), key=len, reverse=True)
    return re.compile(re.sub("%[0-9A-F]{2}", r"(?i:\g<0>)", "|".join(longest_first)))


class PollErrorLog:
    def __init__(self, secret: str) -> None:
        self.secret = masking_pattern(secret)
        self.logged: dict[str, set[Failure]] = {}

    def failed(self, worker: str, exc: BaseException) -> None:
        logged = self.logged.setdefault(worker, set())
        failure = failure_of(exc)
        if failure in logged:
            return
        logged.add(failure)
        cause = "".join(traceback.format_exception(exc)).rstrip()
        cause = self.secret.sub("[agent token]", cause)
        log.warning("worker %s: poll failed with %s\n%s", worker, type(exc).__name__, cause)

    def recovered(self, worker: str) -> None:
        self.logged.pop(worker, None)
