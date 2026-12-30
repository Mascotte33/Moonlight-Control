PHASE_STARTS = (
    (1, "2026-11-23"),
    (2, "2026-12-07T14:12:36Z"),
    (3, "2026-12-07T22:57:21Z"),
    (4, "2026-12-10T14:33:54Z"),
    (5, "2026-12-11T11:06:25Z"),
    (6, "2026-12-19T09:15:42Z"),
    (7, "2026-12-28T14:29:23Z"),
)


def phase_of(day, later=()):
    found = 0
    for number, start in (*PHASE_STARTS, *later):
        if day >= start:
            found = number
    return found
