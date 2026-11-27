"""Generate data/stands.csv and data/flights.csv.

Seeded, so running it twice gives byte-identical files.
Run:  python -m stand_alloc.generate_data
"""

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

from stand_alloc import config

# --- Stand layout ----------------------------------------------------------
# 5 PLB + 9 remote. PLB is deliberately scarce: ~40 flights over 6 hours
# cannot all get a bridge, so the "prefer PLB" logic actually has to choose.
STANDS = [
    ("C01", "PLB", "L"),
    ("C02", "PLB", "L"),
    ("C03", "PLB", "M"),
    ("C04", "PLB", "M"),
    ("C05", "PLB", "S"),
    ("R01", "REMOTE", "L"),
    ("R02", "REMOTE", "L"),
    ("R03", "REMOTE", "M"),
    ("R04", "REMOTE", "M"),
    ("R05", "REMOTE", "M"),
    ("R06", "REMOTE", "S"),
    ("R07", "REMOTE", "M"),
    ("R08", "REMOTE", "L"),
    ("R09", "REMOTE", "M"),
]

# --- Flight mix ------------------------------------------------------------
NUM_VALID_FLIGHTS = 40
# Share of each aircraft size: mostly narrow-body (M), some regional (S),
# few wide-body (L). Roughly what a mid-size European airport sees.
SIZE_WEIGHTS = {"S": 0.30, "M": 0.50, "L": 0.20}
# Ground time range (minutes) per size. Bigger aircraft take longer to turn.
GROUND_MINUTES = {"S": (35, 60), "M": (45, 90), "L": (75, 150)}
# Morning bank: this share of arrivals lands in the first 3 hours, which
# creates the peak where stands run out. The rest spread over the window.
MORNING_PEAK_SHARE = 0.45
MORNING_PEAK_MINUTES = 180
# Latest arrival offset (minutes after window start). Keeps arrivals inside
# the window with a little room.
LAST_ARRIVAL_MINUTES = 345
# Times are rounded to 5 minutes, like a real schedule.
TIME_STEP_MINUTES = 5

AIRLINE_CODES = ["AX", "BQ", "CZ", "DL", "EV", "FR", "GA", "HV", "KL", "LO"]


def _iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def _round_to_step(minutes: int) -> int:
    return minutes - minutes % TIME_STEP_MINUTES


def _make_valid_flights(rng: random.Random) -> list[dict]:
    flights = []
    used_ids: set[str] = set()
    sizes = list(SIZE_WEIGHTS)
    weights = list(SIZE_WEIGHTS.values())
    for _ in range(NUM_VALID_FLIGHTS):
        flight_id = None
        while flight_id is None or flight_id in used_ids:
            flight_id = f"{rng.choice(AIRLINE_CODES)}{rng.randint(100, 999)}"
        used_ids.add(flight_id)

        size = rng.choices(sizes, weights)[0]
        if rng.random() < MORNING_PEAK_SHARE:
            offset = rng.randint(0, MORNING_PEAK_MINUTES)
        else:
            offset = rng.randint(0, LAST_ARRIVAL_MINUTES)
        arrival = config.WINDOW_START + timedelta(minutes=_round_to_step(offset))
        low, high = GROUND_MINUTES[size]
        ground = _round_to_step(rng.randint(low, high))
        departure = arrival + timedelta(minutes=ground)
        flights.append(
            {
                "flight_id": flight_id,
                "aircraft_size": size,
                "arrival_time": _iso(arrival),
                "departure_time": _iso(departure),
            }
        )
    return flights


def _make_bad_rows(duplicate_of: dict) -> list[dict]:
    """Hand-written broken rows, one per kind of problem the loader must catch.

    The last two are fixable (the loader repairs them and records the change);
    the rest are dropped with a reason.
    """
    d = config.PLANNING_DATE
    return [
        # departure before arrival
        {"flight_id": "CZ411", "aircraft_size": "M",
         "arrival_time": f"{d}T09:20:00Z", "departure_time": f"{d}T08:50:00Z"},
        # size that does not exist
        {"flight_id": "DL902", "aircraft_size": "XL",
         "arrival_time": f"{d}T07:40:00Z", "departure_time": f"{d}T09:10:00Z"},
        # missing arrival time
        {"flight_id": "EV318", "aircraft_size": "S",
         "arrival_time": "", "departure_time": f"{d}T10:05:00Z"},
        # same flight_id as an earlier row, different times
        {"flight_id": duplicate_of["flight_id"], "aircraft_size": duplicate_of["aircraft_size"],
         "arrival_time": f"{d}T11:00:00Z", "departure_time": f"{d}T11:45:00Z"},
        # time that cannot be parsed
        {"flight_id": "FR207", "aircraft_size": "M",
         "arrival_time": f"{d} 7.45", "departure_time": f"{d}T08:30:00Z"},
        # arrives after the planning window closes
        {"flight_id": "GA550", "aircraft_size": "L",
         "arrival_time": f"{d}T13:10:00Z", "departure_time": f"{d}T15:00:00Z"},
        # missing flight_id
        {"flight_id": "", "aircraft_size": "S",
         "arrival_time": f"{d}T08:00:00Z", "departure_time": f"{d}T08:40:00Z"},
        # zero ground time
        {"flight_id": "HV640", "aircraft_size": "S",
         "arrival_time": f"{d}T10:30:00Z", "departure_time": f"{d}T10:30:00Z"},
        # FIXABLE: lowercase size with stray spaces
        {"flight_id": "KL318", "aircraft_size": " m ",
         "arrival_time": f"{d}T09:05:00Z", "departure_time": f"{d}T10:15:00Z"},
        # FIXABLE: timestamp with no timezone (we assume UTC)
        {"flight_id": "LO129", "aircraft_size": "S",
         "arrival_time": f"{d}T10:40:00", "departure_time": f"{d}T11:25:00"},
    ]


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(stands_path: Path = config.STANDS_CSV,
             flights_path: Path = config.FLIGHTS_CSV,
             seed: int = config.RANDOM_SEED) -> None:
    rng = random.Random(seed)

    stand_rows = [{"stand_id": s, "stand_type": t, "max_size": m} for s, t, m in STANDS]
    _write_csv(stands_path, ["stand_id", "stand_type", "max_size"], stand_rows)

    valid = _make_valid_flights(rng)
    bad = _make_bad_rows(duplicate_of=valid[0])
    # Bad rows go after the valid ones so the duplicate really is the *second*
    # occurrence; the order within each group is shuffled.
    rng.shuffle(valid)
    rng.shuffle(bad)
    _write_csv(flights_path,
               ["flight_id", "aircraft_size", "arrival_time", "departure_time"],
               valid + bad)


if __name__ == "__main__":
    generate()
    print(f"Wrote {config.STANDS_CSV}")
    print(f"Wrote {config.FLIGHTS_CSV}")
