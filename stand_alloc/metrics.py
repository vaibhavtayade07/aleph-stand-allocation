"""Numbers a planner can use to judge the plan.

Scope used throughout, unless a metric says otherwise:
  "valid flights" = flights that passed the data checks (incl. fixed rows).
  The loader only accepts flights arriving 06:00-12:00 UTC, so every valid
  flight arrives inside the planning window.
Each metric carries its own description and scope so /metrics is
self-explaining.
"""

from datetime import datetime, timedelta

from stand_alloc import config
from stand_alloc.allocator import ASSIGNED, UNASSIGNED, Allocation
from stand_alloc.loader import DROPPED, FIXED, LoadResult, Stand

WINDOW_MINUTES = (config.WINDOW_END - config.WINDOW_START) / timedelta(minutes=1)


def _pct(part: float, whole: float) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def assignment_rate(allocations: list[Allocation]) -> dict:
    assigned = sum(a.status == ASSIGNED for a in allocations)
    return {
        "value_pct": _pct(assigned, len(allocations)),
        "assigned": assigned,
        "valid_flights": len(allocations),
        "description": "Share of valid flights that got a stand.",
        "scope": "All valid flights arriving 06:00-12:00 UTC.",
    }


def plb_share(allocations: list[Allocation]) -> dict:
    on_plb = sum(a.stand is not None and a.stand.stand_type == "PLB" for a in allocations)
    assigned = sum(a.status == ASSIGNED for a in allocations)
    return {
        "value_pct": _pct(on_plb, len(allocations)),
        "of_assigned_pct": _pct(on_plb, assigned),
        "flights_on_plb": on_plb,
        "description": "Share of flights parked at a PLB (bridge) stand.",
        "scope": "All valid flights arriving 06:00-12:00 UTC "
                 "(of_assigned_pct: only flights that got a stand).",
    }


def unassigned(allocations: list[Allocation]) -> dict:
    items = [
        {"flight_id": a.flight.flight_id, "reason": a.reason}
        for a in allocations if a.status == UNASSIGNED
    ]
    return {
        "count": len(items),
        "flights": items,
        "description": "Flights left without a stand, each with the reason.",
        "scope": "All valid flights arriving 06:00-12:00 UTC.",
    }


def _minutes_inside_window(start: datetime, end: datetime) -> float:
    start = max(start, config.WINDOW_START)
    end = min(end, config.WINDOW_END)
    return max((end - start) / timedelta(minutes=1), 0.0)


def stand_utilisation(allocations: list[Allocation], stands: list[Stand]) -> dict:
    busy = {s.stand_id: 0.0 for s in stands}
    for a in allocations:
        if a.stand is not None:
            busy[a.stand.stand_id] += _minutes_inside_window(a.flight.arrival, a.flight.departure)

    per_stand = {sid: _pct(minutes, WINDOW_MINUTES) for sid, minutes in busy.items()}
    per_type = {}
    for stand_type in config.STAND_TYPES:
        ids = [s.stand_id for s in stands if s.stand_type == stand_type]
        per_type[stand_type] = _pct(sum(busy[i] for i in ids), WINDOW_MINUTES * len(ids))
    return {
        "per_stand_pct": per_stand,
        "per_type_pct": per_type,
        "description": "Share of the 6-hour window each stand has an aircraft on it "
                       "(arrival to departure; the buffer is not counted as busy).",
        "scope": "Assigned flights only; time clipped to 06:00-12:00 UTC, so a "
                 "flight departing after 12:00 only counts until 12:00.",
    }


def peak_ground_demand(allocations: list[Allocation], stands: list[Stand]) -> dict:
    """Most aircraft that want to be on the ground at the same moment."""
    events = []
    for a in allocations:
        events.append((a.flight.arrival, 1))
        events.append((a.flight.departure, -1))
    # At equal times process departures (-1) first: a stand freed at 08:00
    # is not double-counted with an arrival at 08:00.
    events.sort()
    current = peak = 0
    peak_at = None
    for when, delta in events:
        current += delta
        if current > peak:
            peak, peak_at = current, when
    return {
        "peak_aircraft": peak,
        "peak_at": peak_at.strftime("%H:%M") if peak_at else None,
        "total_stands": len(stands),
        "plb_stands": sum(s.stand_type == "PLB" for s in stands),
        "description": "Most valid flights on the ground at one moment, against the "
                       "number of stands. Ignores the buffer and aircraft size, so it "
                       "is a lower bound on how many stands the peak really needs.",
        "scope": "All valid flights (assigned or not), whole ground time.",
    }


def data_quality(load: LoadResult) -> dict:
    flight_issues = [i for i in load.issues if i.file == "flights.csv"]
    dropped = sum(i.action == DROPPED for i in flight_issues)
    fixed = sum(i.action == FIXED for i in flight_issues)
    return {
        "flight_rows_read": load.flight_rows_read,
        "kept_unchanged": load.flight_rows_read - dropped - fixed,
        "kept_after_fix": fixed,
        "dropped": dropped,
        "stand_rows_dropped": sum(i.file == "stands.csv" and i.action == DROPPED
                                  for i in load.issues),
        "description": "How much of the input could be used as-is, after a fix, or not at all.",
        "scope": "Every row in flights.csv (and stands.csv for stand_rows_dropped).",
    }


def compute_all(load: LoadResult, allocations: list[Allocation]) -> dict:
    return {
        "assignment_rate": assignment_rate(allocations),
        "plb_share": plb_share(allocations),
        "unassigned": unassigned(allocations),
        "stand_utilisation": stand_utilisation(allocations, load.stands),
        "peak_ground_demand": peak_ground_demand(allocations, load.stands),
        "data_quality": data_quality(load),
        "settings": {
            "buffer_minutes": config.BUFFER_MINUTES,
            "window_utc": f"{config.WINDOW_START:%Y-%m-%d %H:%M}-{config.WINDOW_END:%H:%M}",
        },
    }
