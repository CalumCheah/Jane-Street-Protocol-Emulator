"""PIO divider eligible ticks from edge-sampled inputs on a 60 MHz clock."""

from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction


SYSTEM_CLOCK_HZ = 60_000_000
SYSTEM_CLOCK_PERIOD_NS = Fraction(1_000_000_000, SYSTEM_CLOCK_HZ)


@dataclass(frozen=True)
class DividerInputs:
    """Values settled immediately before one system rising edge."""

    run: bool
    restart_pulse: bool
    div_int: int
    div_frac: int

    def __post_init__(self) -> None:
        if not isinstance(self.div_int, int) or not 0 <= self.div_int < 65_536:
            raise ValueError("div_int must fit in 16 bits")
        if not isinstance(self.div_frac, int) or not 0 <= self.div_frac < 256:
            raise ValueError("div_frac must fit in 8 bits")


class ClockDivider:
    """Step one system edge at a time, starting with an explicit RESTART."""

    def __init__(self) -> None:
        self._started = False
        self._phase = 0
        self._running_edges_to_skip = 0

    @property
    def phase(self) -> int:
        """Fractional accumulator after the most recently sampled edge."""
        return self._phase

    def step(self, inputs: DividerInputs) -> bool:
        """Sample an edge and return whether it is eligible for a tick."""
        if inputs.restart_pulse:
            self._started = True
            self._phase = 0
            self._running_edges_to_skip = 0
            return False
        if not self._started:
            raise ValueError("the first system edge must assert restart_pulse")
        if not inputs.run:
            return False
        if self._running_edges_to_skip:
            self._running_edges_to_skip -= 1
            return False

        carry, self._phase = divmod(self._phase + inputs.div_frac, 256)
        period = (inputs.div_int or 65_536) + carry
        self._running_edges_to_skip = period - 1
        return True


def eligible_tick_edges(snapshots: Iterable[DividerInputs]) -> tuple[int, ...]:
    """Return all eligible system edge indices relative to the initial RESTART.

    The first snapshot is R (index 0). Later RESTART edges clear the divider
    state within the same timeline.
    """
    divider = ClockDivider()
    edges = iter(snapshots)
    first = next(edges, None)
    if first is None:
        raise ValueError("the schedule requires a RESTART snapshot")
    divider.step(first)
    return tuple(index for index, inputs in enumerate(edges, 1) if divider.step(inputs))
