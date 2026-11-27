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
