import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts" / "ci"))
import phase  # noqa: E402


def test_phase_2_boundaries():
    assert phase.phase_of("2026-12-07T14:12:35Z") == 1
    assert phase.phase_of("2026-12-07T14:12:36Z") == 2


def test_date_only_values_still_classified():
    assert phase.phase_of("2026-11-22") == 0
    assert phase.phase_of("2026-11-23") == 1
    assert phase.phase_of("2026-12-07") == 1
    assert phase.phase_of("2026-12-08") == 2


def test_phase_starts_ordered():
    starts = [s for _, s in phase.PHASE_STARTS]
    assert starts == sorted(starts)
