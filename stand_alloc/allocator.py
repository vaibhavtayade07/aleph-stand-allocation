"""Assign each valid flight to a stand (or leave it unassigned, with a reason).

Method: greedy, in arrival order.
  1. Sort flights by arrival time (ties: larger aircraft first, then flight_id).
  2. For each flight, list the stands it fits on that are free at its arrival
     (previous aircraft on that stand departed at least BUFFER before).
  3. Pick the best one by: PLB before REMOTE, then the smallest stand that
     fits (keeps big stands free for big aircraft), then stand_id.
  4. If none is free, the flight is unassigned and we say why.

Because flights are placed in arrival order, the last flight placed on a stand
is always the one that leaves it latest, so checking only that flight is
enough to guarantee the stand is free.

`check_hard_rules` re-verifies the three rules independently of the allocator,
so a bug in the allocator cannot silently produce an illegal plan.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from stand_alloc import config
from stand_alloc.loader import Flight, Stand

ASSIGNED = "assigned"
UNASSIGNED = "unassigned"


@dataclass
class Allocation:
    flight: Flight
    stand: Stand | None
    status: str  # ASSIGNED or UNASSIGNED
    reason: str  # why this stand / why no stand


def fits(flight: Flight, stand: Stand) -> bool:
    return config.SIZE_RANK[flight.aircraft_size] <= config.SIZE_RANK[stand.max_size]


def _stand_preference(stand: Stand) -> tuple:
    """Lower sorts first: PLB, then smallest size, then id for determinism."""
    return (
        stand.stand_type != config.PREFERRED_STAND_TYPE,
        config.SIZE_RANK[stand.max_size],
        stand.stand_id,
    )


def _flight_order(flight: Flight) -> tuple:
    return (flight.arrival, -config.SIZE_RANK[flight.aircraft_size], flight.flight_id)


def _hhmm(ts: datetime) -> str:
    return ts.strftime("%H:%M")


def _explain_assignment(stand: Stand, fitting: list[Stand]) -> str:
    if stand.stand_type == config.PREFERRED_STAND_TYPE:
        return f"{stand.stand_type} stand, smallest free stand that fits"
    if any(s.stand_type == config.PREFERRED_STAND_TYPE for s in fitting):
        return "remote: every PLB stand that fits was occupied or inside the buffer"
    return "remote: no PLB stand is large enough for this aircraft"


def _explain_unassigned(flight: Flight, fitting: list[Stand],
                        free_from: dict[str, datetime], buffer: timedelta) -> str:
    if not fitting:
        return f"no stand can take size {flight.aircraft_size}"
    # Every fitting stand is busy, so every one of them is in free_from.
    soonest = min(fitting, key=lambda s: (free_from[s.stand_id], s.stand_id))
    return (
        f"all {len(fitting)} stands that fit size {flight.aircraft_size} are occupied "
        f"at {_hhmm(flight.arrival)} (incl. {int(buffer.total_seconds() // 60)}-min buffer); "
        f"earliest one free is {soonest.stand_id} at {_hhmm(free_from[soonest.stand_id])}"
    )


def allocate(flights: list[Flight], stands: list[Stand],
             buffer: timedelta = config.BUFFER) -> list[Allocation]:
    """Return one Allocation per flight, in arrival order."""
    # Earliest time the next aircraft may arrive on each stand
    # (last departure + buffer). A stand that has had no aircraft is not in it.
    free_from: dict[str, datetime] = {}
    result: list[Allocation] = []

    for flight in sorted(flights, key=_flight_order):
        fitting = [s for s in stands if fits(flight, s)]
        free = [
            s for s in fitting
            if s.stand_id not in free_from or free_from[s.stand_id] <= flight.arrival
        ]
        if not free:
            reason = _explain_unassigned(flight, fitting, free_from, buffer)
            result.append(Allocation(flight, None, UNASSIGNED, reason))
            continue

        stand = min(free, key=_stand_preference)
        free_from[stand.stand_id] = flight.departure + buffer
        reason = _explain_assignment(stand, fitting)
        result.append(Allocation(flight, stand, ASSIGNED, reason))

    return result


def check_hard_rules(allocations: list[Allocation],
                     buffer: timedelta = config.BUFFER) -> list[str]:
    """Return a list of rule violations. An empty list means the plan is legal."""
    violations: list[str] = []
    by_stand: dict[str, list[Allocation]] = {}
    for a in allocations:
        if a.stand is None:
            continue
        if not fits(a.flight, a.stand):
            violations.append(
                f"{a.flight.flight_id} (size {a.flight.aircraft_size}) does not fit "
                f"{a.stand.stand_id} (max {a.stand.max_size})"
            )
        by_stand.setdefault(a.stand.stand_id, []).append(a)

    for stand_id, items in by_stand.items():
        items.sort(key=lambda a: a.flight.arrival)
        for prev, nxt in zip(items, items[1:]):
            gap = nxt.flight.arrival - prev.flight.departure
            if gap < timedelta(0):
                violations.append(
                    f"{stand_id}: {prev.flight.flight_id} and {nxt.flight.flight_id} overlap"
                )
            elif gap < buffer:
                violations.append(
                    f"{stand_id}: only {gap} between {prev.flight.flight_id} and "
                    f"{nxt.flight.flight_id} (buffer is {buffer})"
                )
    return violations


def move(allocations: list[Allocation], flight_id: str,
         stand: Stand | None) -> list[Allocation]:
    """Return a copy of the plan with one flight moved by a planner (stand=None: no stand).

    It does not check the rules; run check_hard_rules on the result before using it.
    Raises KeyError if the flight is not in the plan.
    """
    old = next((a for a in allocations if a.flight.flight_id == flight_id), None)
    if old is None:
        raise KeyError(flight_id)
    was = old.stand.stand_id if old.stand else "no stand"
    if stand is None:
        new = Allocation(old.flight, None, UNASSIGNED, f"moved off {was} by a planner")
    else:
        new = Allocation(old.flight, stand, ASSIGNED, f"moved by a planner (was {was})")
    return [new if a is old else a for a in allocations]
