PHASE_STARTS = ((1, "2026-11-23"),)


def phase_of(day):
    found = 0
    for number, start in PHASE_STARTS:
        if day[:10] >= start:
            found = number
    return found
