import pytest
from fastapi.testclient import TestClient

from stand_alloc.api import create_app


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as c:  # "with" runs the start-up that builds the plan
        yield c


def test_allocations_lists_every_valid_flight(client):
    body = client.get("/allocations").json()
    assert body
    for item in body:
        assert item["status"] in ("assigned", "unassigned")
        assert item["reason"]
        assert (item["stand_id"] is None) == (item["status"] == "unassigned")


def test_stand_flights_are_in_time_order(client):
    body = client.get("/stands/C01").json()
    arrivals = [f["arrival_time"] for f in body["flights"]]
    assert arrivals == sorted(arrivals)
    assert all(f["stand_id"] == "C01" for f in body["flights"])


def test_unknown_stand_is_404(client):
    assert client.get("/stands/Z99").status_code == 404


def test_metrics_and_data_issues(client):
    metrics = client.get("/metrics").json()
    for key in ("assignment_rate", "plb_share", "unassigned", "stand_utilisation"):
        assert "description" in metrics[key] and "scope" in metrics[key]
    issues = client.get("/data-issues").json()
    assert {i["action"] for i in issues} == {"dropped", "fixed"}


# --- Manual moves -------------------------------------------------------------
# A small fixed schedule, so each test knows exactly which moves are legal.
# Computed plan: A -> C01 (PLB), B -> R01 (C01 busy), C -> C01 (A left 07:00 + 15 min buffer).

from stand_alloc.loader import LoadResult
from tests.helpers import flight, stand


@pytest.fixture
def small():
    load = LoadResult(
        stands=[stand("C01", "PLB", "M"), stand("R01", "REMOTE", "M"), stand("R02", "REMOTE", "S")],
        flights=[flight("A", "M", "06:00", "07:00"), flight("B", "M", "06:30", "07:30"),
                 flight("C", "S", "07:30", "08:00")],
    )
    with TestClient(create_app(load)) as c:  # fresh app per test: moves change state
        yield c


def stands_of(client):
    return {a["flight_id"]: a["stand_id"] for a in client.get("/allocations").json()}


def test_legal_move_is_applied_and_marked(small):
    assert stands_of(small) == {"A": "C01", "B": "R01", "C": "C01"}
    r = small.post("/allocations/C/move", json={"stand_id": "R02"})
    assert r.status_code == 200
    assert r.json()["moved"] is True and "planner" in r.json()["reason"]
    assert stands_of(small)["C"] == "R02"
    assert small.get("/metrics").json()["plb_share"]["flights_on_plb"] == 1  # metrics follow the move


def test_move_onto_busy_stand_is_refused_and_plan_unchanged(small):
    before = stands_of(small)
    r = small.post("/allocations/B/move", json={"stand_id": "C01"})  # overlaps A
    assert r.status_code == 409
    assert any("overlap" in p for p in r.json()["detail"]["problems"])
    assert stands_of(small) == before


def test_move_inside_buffer_and_too_small_stand_are_refused(small):
    assert small.post("/allocations/C/move", json={"stand_id": "R01"}).status_code == 409  # B left 07:30
    r = small.post("/allocations/A/move", json={"stand_id": "R02"})  # M on an S stand
    assert r.status_code == 409 and "does not fit" in r.json()["detail"]["problems"][0]


def test_options_match_what_move_allows(small):
    opts = {o["stand_id"]: o["allowed"] for o in small.get("/allocations/C/options").json()}
    assert opts == {"C01": True, "R01": False, "R02": True}


def test_unassign_and_reset(small):
    assert small.post("/allocations/A/move", json={"stand_id": None}).status_code == 200
    assert stands_of(small)["A"] is None
    small.post("/reset")
    assert stands_of(small) == {"A": "C01", "B": "R01", "C": "C01"}
    assert not any(a["moved"] for a in small.get("/allocations").json())


def test_unknown_flight_or_stand_is_404(small):
    assert small.post("/allocations/ZZ/move", json={"stand_id": "C01"}).status_code == 404
    assert small.post("/allocations/A/move", json={"stand_id": "Z99"}).status_code == 404
