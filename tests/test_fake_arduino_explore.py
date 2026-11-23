"""Property-based exploration of the firmware emulator (the Bombadil idea).

Hypothesis sends random sequences of wire lines (valid commands, near misses and
garbage), moves the clock and flips the kill switch. After every step it checks
the safety rules from CLAUDE.md against a small model of what is held. A failure
shrinks to the shortest sequence of lines that still breaks.
"""

from __future__ import annotations

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from mlc.sim.fake_arduino import WATCHDOG_S, FirmwareEmulator

KEYS = ["w", "a", "1", "f1", "f12", "shift", "ctrl", "space", "esc", "up", "F5"]
BAD_KEYS = ["f0", "f25", "ü", "ctrlx", "", "+"]


@st.composite
def combos(draw: st.DrawFn) -> str:
    return "+".join(draw(st.lists(st.sampled_from(KEYS), min_size=1, max_size=3)))


lines = st.one_of(
    st.builds(lambda c, k: f"{c} {k}", st.sampled_from("KDU"), combos()),
    st.builds(lambda c, k: f"{c} {k}", st.sampled_from("KDU"), st.sampled_from(BAD_KEYS)),
    st.builds(lambda c, b: f"{c} {b}", st.sampled_from("CHR"), st.sampled_from(["L", "R", "M"])),
    st.builds(
        lambda c, a, b: f"{c} {a} {b}",
        st.sampled_from("MA"),
        st.integers(-5000, 40000),
        st.integers(-5000, 40000),
    ),
    st.sampled_from(["P", "X", "", "PP", "X now", "P 1", "M 1.5 2", "K", "Q"]),
    st.text(max_size=20),
)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class FirmwareExplorer(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.clock = Clock()
        self.emu = FirmwareEmulator(clock=self.clock)
        self.model_keys: set[str] = set()
        self.model_buttons: set[str] = set()

    @rule(line=lines)
    def send(self, line: str) -> None:
        keys_before, buttons_before = set(self.emu.held_keys), set(self.emu.held_buttons)
        reply = self.emu.process_line(line)
        assert reply in {"OK", "ERR", "PONG"}, f"{line!r} -> {reply!r}"
        tok = line.split()
        if reply == "ERR" or not tok:
            if not self.emu.kill_switch:
                assert self.emu.held_keys == keys_before, f"ERR line {line!r} changed keys"
                assert self.emu.held_buttons == buttons_before, f"ERR line {line!r} changed buttons"
            return
        cmd, args = tok[0], tok[1:]
        keys = {k.lower() for a in args for k in a.split("+") if k}
        if cmd == "D":
            self.model_keys |= keys
        elif cmd == "U":
            self.model_keys -= keys
        elif cmd == "H":
            self.model_buttons.add(args[0])
        elif cmd == "R":
            self.model_buttons.discard(args[0])
        elif cmd == "X":
            self.model_keys.clear()
            self.model_buttons.clear()
            assert not self.emu.anything_held, "X left something held"
        if self.emu.kill_switch:
            self.model_keys.clear()
            self.model_buttons.clear()

    @rule(seconds=st.sampled_from([0.1, 1.0, WATCHDOG_S - 0.1, WATCHDOG_S, 30.0]))
    def silence(self, seconds: float) -> None:
        self.clock.t += seconds
        self.emu.tick()
        if self.clock.t - self.emu.last_command >= WATCHDOG_S:
            assert not self.emu.anything_held, "watchdog did not release after silence"
            self.model_keys.clear()
            self.model_buttons.clear()

    @rule(engaged=st.booleans())
    def kill_switch(self, engaged: bool) -> None:
        self.emu.kill_switch = engaged
        self.emu.tick()
        if engaged:
            self.model_keys.clear()
            self.model_buttons.clear()

    @invariant()
    def held_matches_model(self) -> None:
        assert self.emu.held_keys == self.model_keys
        assert self.emu.held_buttons == self.model_buttons

    @invariant()
    def kill_switch_means_nothing_held(self) -> None:
        if self.emu.kill_switch:
            assert not self.emu.anything_held


FirmwareExplorer.TestCase.settings = settings(
    max_examples=300, stateful_step_count=40, suppress_health_check=[HealthCheck.too_slow]
)
TestFirmwareExplorer = FirmwareExplorer.TestCase
