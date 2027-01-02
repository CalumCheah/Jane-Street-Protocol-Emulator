"""Directed input windows and expected enable schedules for VT-03."""

from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import product, repeat

from verification.oracles.clkdiv import DividerInputs


STARTUP_RESET_STIMULUS = {
    "events_ps": [
        {"time": 0, "asserted": True},
        {"time": 33_333, "asserted": False},  # Second falling edge at 60 MHz.
    ],
    "first_restart_edge": 3,
}


@dataclass(frozen=True)
class Span:
    edges: int
    inputs: DividerInputs


@dataclass(frozen=True)
class Scenario:
    name: str
    spans: tuple[Span, ...]
    expected_ticks: tuple[int, ...]

    @property
    def last_edge(self) -> int:
        return sum(span.edges for span in self.spans)

    def snapshots(self) -> Iterator[DividerInputs]:
        yield replace(self.spans[0].inputs, restart_pulse=True)
        for span in self.spans:
            yield from repeat(span.inputs, span.edges)


def continuous_windows() -> Iterator[Scenario]:
    for integer, fraction in product((0, 1, 2, 65535), (0, 1, 127, 128, 255)):
        count = 257 if integer in (1, 2) else 8
        period = integer or 65536
        tick_edges = tuple(1 + k * period + k * fraction // 256 for k in range(count + 1))
        yield Scenario(
            f"continuous-{integer}-{fraction}",
            (Span(tick_edges[-1] - 1, DividerInputs(True, False, integer, fraction)),),
            tick_edges[:-1],
        )


def run(edges: int, integer: int, fraction: int) -> Span:
    return Span(edges, DividerInputs(True, False, integer, fraction))


def stop(edges: int, integer: int, fraction: int) -> Span:
    return Span(edges, DividerInputs(False, False, integer, fraction))


def restart(integer: int, fraction: int, *, running: bool = True) -> Span:
    return Span(1, DividerInputs(running, True, integer, fraction))


CONTROL_WINDOWS = (
    Scenario("pause-before-due", (run(2, 3, 128), stop(2, 3, 128), run(9, 3, 128)),
             (1, 6, 10, 13)),
    Scenario("pause-on-due", (run(3, 3, 128), stop(2, 3, 128), run(8, 3, 128)),
             (1, 6, 10, 13)),
    Scenario("pause-after-due", (run(4, 3, 128), stop(2, 3, 128), run(7, 3, 128)),
             (1, 4, 10, 13)),
    Scenario("pause-after-tick-nonzero-phase", (run(4, 3, 127), stop(2, 3, 127), run(10, 3, 127)),
             (1, 4, 9, 13, 16)),
    Scenario("pause-without-edit-or-carry", (run(2, 2, 127), stop(2, 2, 127), run(7, 2, 127)),
             (1, 5, 7, 10)),
    Scenario("pause-edit-carry", (run(2, 3, 128), stop(2, 3, 128), stop(1, 1, 255), run(6, 1, 255)),
             (1, 7, 9, 11)),
    Scenario("pause-edit-no-carry", (run(2, 2, 128), stop(2, 1, 127), run(6, 1, 127)),
             (1, 5, 6, 8, 9)),
    Scenario("pause-edit-int-only", (run(1, 3, 128), stop(1, 3, 128), stop(2, 1, 128), run(9, 1, 128)),
             (1, 7, 9, 10, 12, 13)),
    Scenario("pause-edit-frac-only", (run(1, 3, 128), stop(1, 3, 128), stop(1, 3, 255), run(12, 3, 255)),
             (1, 6, 10, 14)),
    Scenario(
        "reload-live-config-at-due-edge",
        (run(1, 3, 128), stop(1, 3, 128), stop(1, 3, 127), run(2, 4, 126), run(8, 1, 255)),
        (1, 6, 8, 10, 12),
    ),
    Scenario("pause-through-zero-frac", (run(1, 1, 128), stop(1, 1, 0), run(2, 1, 0), stop(1, 1, 128),
                                        run(6, 1, 128)),
             (1, 3, 4, 6, 8, 9, 11)),
    Scenario("restart-while-stopped", (stop(3, 2, 128), run(8, 2, 128)),
             (4, 6, 9, 11)),
    Scenario(
        "restart-while-stopped-with-loaded-period",
        (run(1, 2, 128), stop(1, 2, 128), restart(2, 128, running=False),
         stop(3, 2, 128), run(8, 2, 128)),
        (1, 7, 9, 12, 14),
    ),
    Scenario("restart-mid-period", (run(3, 2, 128), restart(2, 128), run(8, 2, 128)),
             (1, 3, 5, 7, 10, 12)),
    Scenario("restart-mid-period-nonzero-phase", (run(3, 2, 127), restart(2, 127), run(8, 2, 127)),
             (1, 3, 5, 7, 9, 12)),
    Scenario("restart-on-due-carry", (run(2, 2, 128), restart(2, 128), run(8, 2, 128)),
             (1, 4, 6, 9, 11)),
    Scenario("restart-on-due-no-carry", (run(2, 2, 127), restart(2, 127), run(8, 2, 127)),
             (1, 4, 6, 8, 11)),
    Scenario("restart-on-due-edit-carry", (run(2, 2, 128), stop(1, 1, 255), restart(1, 255), run(6, 1, 255)),
             (1, 5, 6, 8, 10)),
    Scenario("restart-on-due-edit-no-carry", (run(2, 2, 128), stop(1, 1, 127), restart(1, 127), run(6, 1, 127)),
             (1, 5, 6, 7, 9, 10)),
    Scenario(
        "hold-and-restart-long-carry-period",
        (
            run(1, 1, 128), stop(1, 0, 255), run(1, 0, 255),
            stop(2, 2, 131), run(65_537, 2, 131),
            stop(1, 0, 255), run(3, 0, 255), stop(1, 2, 255),
            restart(2, 255, running=False), stop(2, 2, 255), run(9, 2, 255),
        ),
        (1, 3, 65542, 65546, 65551, 65553, 65556, 65559),
    ),
)

SCENARIOS = (*continuous_windows(), *CONTROL_WINDOWS)
