"""Read stands.csv and flights.csv, check every row, and record what we did.

Policy: a row is either kept as-is, kept after a fix, or dropped. Every fix and
every drop produces a DataIssue with a reason a planner can read. Nothing is
skipped silently: rows_read == kept + dropped, always.
"""

import csv
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from stand_alloc import config

FLIGHT_COLUMNS = ("flight_id", "aircraft_size", "arrival_time", "departure_time")
STAND_COLUMNS = ("stand_id", "stand_type", "max_size")

FIXED = "fixed"
DROPPED = "dropped"


@dataclass(frozen=True)
class Stand:
    stand_id: str
    stand_type: str  # "PLB" or "REMOTE"
    max_size: str    # "S", "M" or "L"


@dataclass(frozen=True)
class Flight:
    flight_id: str
    aircraft_size: str
    arrival: datetime    # timezone-aware, UTC
    departure: datetime  # timezone-aware, UTC


@dataclass
class DataIssue:
    file: str           # "flights.csv" or "stands.csv"
    line: int           # line number in the file (header is line 1)
    raw: dict           # the row exactly as read
    action: str         # FIXED or DROPPED
    reasons: list[str]


@dataclass
class LoadResult:
    stands: list[Stand] = field(default_factory=list)
    flights: list[Flight] = field(default_factory=list)
    issues: list[DataIssue] = field(default_factory=list)
    flight_rows_read: int = 0
    stand_rows_read: int = 0


class SchemaError(ValueError):
    """The file itself is unusable (e.g. a required column is missing)."""


# --- Small parsing helpers -------------------------------------------------

def _clean(value: str | None) -> str:
    return (value or "").strip()


def parse_utc(text: str) -> tuple[datetime | None, str | None, str | None]:
    """Parse an ISO-8601 timestamp.

    Returns (value, error, fix_note). Exactly one of value/error is set.
    A timestamp with no timezone is accepted as UTC and reported as a fix.
    A timestamp in another timezone is converted to UTC and reported as a fix.
    """
    if not text:
        return None, "missing", None
    # Python 3.10's fromisoformat does not accept a trailing "Z".
    normalised = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        value = datetime.fromisoformat(normalised)
    except ValueError:
        return None, f"'{text}' is not a valid ISO-8601 time", None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc), None, f"'{text}' had no timezone; assumed UTC"
    if value.utcoffset() != timedelta(0):
        return value.astimezone(timezone.utc), None, f"'{text}' converted to UTC"
    return value, None, None


def _read_rows(path: Path, required: tuple[str, ...]) -> list[tuple[int, dict]]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise SchemaError(f"{path.name} is missing column(s): {', '.join(missing)}")
        # line 1 is the header, so the first data row is line 2
        return [(line, row) for line, row in enumerate(reader, start=2)]


# --- Stands ----------------------------------------------------------------

def load_stands(path: Path, result: LoadResult) -> None:
    seen: set[str] = set()
    for line, row in _read_rows(path, STAND_COLUMNS):
        result.stand_rows_read += 1
        stand_id = _clean(row.get("stand_id"))
        stand_type = _clean(row.get("stand_type")).upper()
        max_size = _clean(row.get("max_size")).upper()

        problems = []
        if not stand_id:
            problems.append("stand_id is missing")
        elif stand_id in seen:
            problems.append(f"duplicate stand_id '{stand_id}'")
        if stand_type not in config.STAND_TYPES:
            problems.append(f"unknown stand_type '{row.get('stand_type')}'")
        if max_size not in config.SIZE_RANK:
            problems.append(f"unknown max_size '{row.get('max_size')}'")

        if problems:
            result.issues.append(DataIssue("stands.csv", line, dict(row), DROPPED, problems))
            continue
        seen.add(stand_id)
        result.stands.append(Stand(stand_id, stand_type, max_size))


# --- Flights ---------------------------------------------------------------

def check_flight_row(row: dict, accepted_ids: dict[str, int]) -> tuple[Flight | None, list[str], list[str]]:
    """Validate one flight row.

    Returns (flight, problems, fixes). If problems is non-empty, flight is None
    and the row must be dropped. All problems are collected, not just the first,
    so the planner sees everything wrong with the row at once.
    """
    problems: list[str] = []
    fixes: list[str] = []

    flight_id = _clean(row.get("flight_id"))
    if not flight_id:
        problems.append("flight_id is missing")
    elif flight_id in accepted_ids:
        problems.append(f"duplicate flight_id; already accepted from line {accepted_ids[flight_id]}")

    raw_size = row.get("aircraft_size") or ""
    size = raw_size.strip().upper()
    if size not in config.SIZE_RANK:
        shown = raw_size if raw_size else "(empty)"
        problems.append(f"aircraft_size '{shown}' is not one of {', '.join(config.SIZE_RANK)}")
    elif size != raw_size:
        fixes.append(f"aircraft_size '{raw_size}' normalised to '{size}'")

    times = {}
    for column in ("arrival_time", "departure_time"):
        value, error, fix = parse_utc(_clean(row.get(column)))
        if error:
            problems.append(f"{column} is {error}" if error == "missing" else f"{column}: {error}")
        if fix:
            fixes.append(f"{column}: {fix}")
        times[column] = value

    arrival, departure = times["arrival_time"], times["departure_time"]
    if arrival and departure:
        if departure < arrival:
            problems.append("departure is before arrival")
        elif departure == arrival:
            problems.append("departure equals arrival (zero ground time)")
    if arrival and not (config.WINDOW_START <= arrival < config.WINDOW_END):
        problems.append(
            f"arrival {arrival:%H:%M} UTC is outside the planning window "
            f"{config.WINDOW_START:%H:%M}-{config.WINDOW_END:%H:%M}"
        )

    if problems:
        return None, problems, fixes
    return Flight(flight_id, size, arrival, departure), problems, fixes


def load_flights(path: Path, result: LoadResult) -> None:
    accepted_ids: dict[str, int] = {}  # flight_id -> line it was accepted from
    for line, row in _read_rows(path, FLIGHT_COLUMNS):
        result.flight_rows_read += 1
        flight, problems, fixes = check_flight_row(row, accepted_ids)
        if problems:
            result.issues.append(DataIssue("flights.csv", line, dict(row), DROPPED, problems))
            continue
        if fixes:
            result.issues.append(DataIssue("flights.csv", line, dict(row), FIXED, fixes))
        accepted_ids[flight.flight_id] = line
        result.flights.append(flight)


def load_all(stands_path: Path = config.STANDS_CSV,
             flights_path: Path = config.FLIGHTS_CSV) -> LoadResult:
    result = LoadResult()
    load_stands(stands_path, result)
    load_flights(flights_path, result)
    return result
