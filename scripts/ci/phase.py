PHASE_STARTS = ((1, "2026-11-23"), (2, "2026-12-07T14:12:36Z"))


def phase_of(day):
    found = 0
    for number, start in PHASE_STARTS:
        if day >= start:
            found = number
    return found
