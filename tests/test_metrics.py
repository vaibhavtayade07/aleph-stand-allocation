from stand_alloc.allocator import allocate
from stand_alloc.metrics import assignment_rate, peak_ground_demand, plb_share, stand_utilisation

from tests.helpers import flight, stand

STANDS = [stand("C01", "PLB", "M"), stand("R01", "REMOTE", "M")]
FLIGHTS = [
    flight("A", "M", "06:00", "09:00"),  # C01
    flight("B", "M", "07:00", "08:00"),  # R01 (C01 busy)
    flight("C", "M", "07:30", "08:30"),  # unassigned (both busy)
    flight("D", "M", "11:00", "13:00"),  # C01, runs past the window end
]


def test_metrics_on_a_hand_checked_case():
    allocations = allocate(FLIGHTS, STANDS)

    rate = assignment_rate(allocations)
    assert (rate["assigned"], rate["valid_flights"], rate["value_pct"]) == (3, 4, 75.0)

    plb = plb_share(allocations)
    assert plb["flights_on_plb"] == 2 and plb["value_pct"] == 50.0

    util = stand_utilisation(allocations, STANDS)
    # C01: 3h (A) + 1h (D, clipped at 12:00) = 4h of 6h
    assert util["per_stand_pct"]["C01"] == 66.7
    # R01: 1h of 6h
    assert util["per_stand_pct"]["R01"] == 16.7

    peak = peak_ground_demand(allocations, STANDS)
    assert peak["peak_aircraft"] == 3 and peak["peak_at"] == "07:30"


def test_departure_and_arrival_at_same_minute_not_double_counted():
    allocations = allocate([flight("A", "M", "06:00", "07:00"),
                            flight("B", "M", "07:00", "08:00")], STANDS)
    assert peak_ground_demand(allocations, STANDS)["peak_aircraft"] == 1
