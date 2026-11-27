"""Tiny builders so tests read like a schedule: flight("A1", "M", "06:00", "07:00")."""

from datetime import datetime, timezone

from stand_alloc import config
from stand_alloc.loader import Flight, Stand


def at(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return config.WINDOW_START.replace(hour=h, minute=m, tzinfo=timezone.utc)


def flight(flight_id: str, size: str, arrive: str, depart: str) -> Flight:
    return Flight(flight_id, size, at(arrive), at(depart))


def stand(stand_id: str, stand_type: str, max_size: str) -> Stand:
    return Stand(stand_id, stand_type, max_size)
