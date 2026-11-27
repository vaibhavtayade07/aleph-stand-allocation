from datetime import timedelta

from stand_alloc import config
from stand_alloc.allocator import ASSIGNED, UNASSIGNED, Allocation, allocate, check_hard_rules
from stand_alloc.loader import load_all

from tests.helpers import flight, stand


def by_id(allocations):
    return {a.flight.flight_id: a for a in allocations}


# --- Hard rule 3: buffer ----------------------------------------------------

def test_next_aircraft_may_arrive_exactly_at_departure_plus_buffer():
    stands = [stand("C01", "PLB", "M")]
    flights = [flight("A", "M", "06:00", "07:00"), flight("B", "M", "07:15", "08:00")]
    result = by_id(allocate(flights, stands, buffer=timedelta(minutes=15)))
    assert result["B"].stand.stand_id == "C01"


def test_one_minute_inside_the_buffer_is_refused():
    stands = [stand("C01", "PLB", "M")]
    flights = [flight("A", "M", "06:00", "07:00"), flight("B", "M", "07:14", "08:00")]
    result = by_id(allocate(flights, stands, buffer=timedelta(minutes=15)))
    assert result["B"].status == UNASSIGNED
    assert "earliest one free is C01 at 07:15" in result["B"].reason


def test_buffer_is_a_parameter():
    stands = [stand("C01", "PLB", "M")]
    flights = [flight("A", "M", "06:00", "07:00"), flight("B", "M", "07:20", "08:00")]
    assert by_id(allocate(flights, stands, buffer=timedelta(minutes=15)))["B"].status == ASSIGNED
    assert by_id(allocate(flights, stands, buffer=timedelta(minutes=30)))["B"].status == UNASSIGNED


# --- Hard rule 2: size ------------------------------------------------------

def test_aircraft_never_placed_on_a_stand_too_small():
    stands = [stand("C01", "PLB", "M"), stand("R01", "REMOTE", "L")]
    result = by_id(allocate([flight("BIG", "L", "06:00", "07:00")], stands))
    assert result["BIG"].stand.stand_id == "R01"
    assert "no PLB stand is large enough" in result["BIG"].reason


# --- Preferences ------------------------------------------------------------

def test_plb_preferred_over_remote():
    stands = [stand("R01", "REMOTE", "M"), stand("C01", "PLB", "M")]
    result = by_id(allocate([flight("A", "M", "06:00", "07:00")], stands))
    assert result["A"].stand.stand_id == "C01"


def test_smallest_fitting_stand_chosen_to_keep_big_stands_free():
    stands = [stand("C01", "PLB", "L"), stand("C02", "PLB", "S")]
    flights = [flight("SMALL", "S", "06:00", "08:00"), flight("BIG", "L", "06:10", "08:00")]
    result = by_id(allocate(flights, stands))
    assert result["SMALL"].stand.stand_id == "C02"
    assert result["BIG"].stand.stand_id == "C01"


def test_falls_back_to_remote_when_plb_busy():
    stands = [stand("C01", "PLB", "M"), stand("R01", "REMOTE", "M")]
    flights = [flight("A", "M", "06:00", "08:00"), flight("B", "M", "06:30", "07:30")]
    result = by_id(allocate(flights, stands))
    assert result["B"].stand.stand_id == "R01"
    assert "every PLB stand that fits was occupied" in result["B"].reason


# --- Known weakness (documented in the README) ------------------------------

def test_known_weakness_long_early_flight_blocks_the_bridge():
    """Greedy gives the only PLB to A because A arrives first. Putting A on the
    remote stand would let both B and C use the bridge: 2 PLB flights, not 1.
    This test pins the current behaviour so a better method shows up as a
    deliberate change, not an accident."""
    stands = [stand("C01", "PLB", "M"), stand("R01", "REMOTE", "M")]
    flights = [flight("A", "M", "06:00", "11:00"),
               flight("B", "M", "06:10", "07:00"),
               flight("C", "M", "07:30", "08:30")]
    result = by_id(allocate(flights, stands))
    on_plb = [fid for fid, a in result.items() if a.stand.stand_type == "PLB"]
    assert on_plb == ["A"]  # better plan exists: ["B", "C"]


# --- The whole plan on the real data ----------------------------------------

def test_real_data_plan_breaks_no_hard_rule():
    load = load_all()
    allocations = allocate(load.flights, load.stands)
    assert check_hard_rules(allocations) == []
    # every valid flight appears exactly once, assigned or with a reason
    assert sorted(a.flight.flight_id for a in allocations) == sorted(f.flight_id for f in load.flights)
    assert all(a.reason for a in allocations)


def test_rule_checker_catches_overlap_buffer_and_size():
    c01 = stand("C01", "PLB", "M")
    bad_plan = [
        Allocation(flight("A", "M", "06:00", "07:00"), c01, ASSIGNED, ""),
        Allocation(flight("B", "M", "06:30", "07:30"), c01, ASSIGNED, ""),   # overlaps A
        Allocation(flight("C", "M", "07:40", "08:00"), c01, ASSIGNED, ""),   # 10 min after B
        Allocation(flight("D", "L", "09:00", "10:00"), c01, ASSIGNED, ""),   # too big
    ]
    violations = check_hard_rules(bad_plan, buffer=config.BUFFER)
    assert any("overlap" in v for v in violations)
    assert any("buffer" in v for v in violations)
    assert any("does not fit" in v for v in violations)
