_received: list[int] = []


def _record(signum: int, frame: object) -> None:
    _received.append(signum)


def terminated_early() -> bool:
    return bool(_received)
