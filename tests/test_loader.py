import csv

import pytest

from stand_alloc import config
from stand_alloc.loader import (DROPPED, FIXED, LoadResult, SchemaError, check_flight_row,
                                load_all, load_flights)

D = config.PLANNING_DATE


def row(flight_id="AB123", size="M", arr=f"{D}T07:00:00Z", dep=f"{D}T08:00:00Z"):
    return {"flight_id": flight_id, "aircraft_size": size,
            "arrival_time": arr, "departure_time": dep}


@pytest.mark.parametrize("bad_row, expected", [
    (row(dep=f"{D}T06:30:00Z"), "departure is before arrival"),
    (row(dep=f"{D}T07:00:00Z"), "zero ground time"),
    (row(size="XL"), "aircraft_size 'XL'"),
    (row(size=""), "aircraft_size '(empty)'"),
    (row(arr=""), "arrival_time is missing"),
    (row(dep=""), "departure_time is missing"),
    (row(arr=f"{D} 7.45"), "not a valid ISO-8601 time"),
    (row(arr=f"{D}T13:00:00Z", dep=f"{D}T14:00:00Z"), "outside the planning window"),
    (row(arr=f"{D}T05:00:00Z"), "outside the planning window"),
    (row(flight_id=""), "flight_id is missing"),
])
def test_bad_rows_are_rejected_with_a_reason(bad_row, expected):
    flight, problems, _ = check_flight_row(bad_row, accepted_ids={})
    assert flight is None
    assert any(expected in p for p in problems), problems


def test_duplicate_flight_id_is_rejected():
    flight, problems, _ = check_flight_row(row(), accepted_ids={"AB123": 2})
    assert flight is None
    assert "duplicate flight_id; already accepted from line 2" in problems


def test_all_problems_in_a_row_are_reported_not_just_the_first():
    _, problems, _ = check_flight_row(row(size="XL", arr=""), accepted_ids={})
    assert len(problems) == 2


@pytest.mark.parametrize("fixable_row, expected_fix", [
    (row(size=" m "), "normalised to 'M'"),
    (row(arr=f"{D}T07:00:00", dep=f"{D}T08:00:00"), "assumed UTC"),
    (row(arr=f"{D}T08:00:00+01:00"), "converted to UTC"),
])
def test_fixable_rows_are_kept_and_the_fix_is_recorded(fixable_row, expected_fix):
    flight, problems, fixes = check_flight_row(fixable_row, accepted_ids={})
    assert problems == []
    assert flight is not None and flight.aircraft_size == "M"
    assert flight.arrival.utcoffset().total_seconds() == 0
    assert any(expected_fix in f for f in fixes), fixes


def test_nothing_is_silently_skipped_in_the_real_data():
    load = load_all()
    flight_issues = [i for i in load.issues if i.file == "flights.csv"]
    dropped = [i for i in flight_issues if i.action == DROPPED]
    # every row read is either kept or dropped-with-a-reason
    assert load.flight_rows_read == len(load.flights) + len(dropped)
    assert all(i.reasons for i in load.issues)
    # the task asks for at least 5 different kinds of bad row
    assert len(dropped) >= 5
    assert len({tuple(i.reasons) for i in dropped}) == len(dropped)  # each a different problem
    assert any(i.action == FIXED for i in flight_issues)


def test_missing_column_fails_loudly(tmp_path):
    path = tmp_path / "flights.csv"
    with path.open("w", newline="") as f:
        csv.writer(f).writerows([["flight_id", "aircraft_size", "arrival_time"],
                                 ["AB1", "M", f"{D}T07:00:00Z"]])
    with pytest.raises(SchemaError, match="departure_time"):
        load_flights(path, LoadResult())
