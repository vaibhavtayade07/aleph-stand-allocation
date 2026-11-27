"""HTTP API over the allocation.

The plan is computed once at start-up from the CSV files and kept in memory.
Run:  uvicorn stand_alloc.api:app --reload
"""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from stand_alloc import config
from stand_alloc.allocator import Allocation, allocate, check_hard_rules
from stand_alloc.loader import DataIssue, LoadResult, load_all
from stand_alloc.metrics import compute_all

STATIC_INDEX = config.PROJECT_ROOT / "static" / "index.html"


@dataclass
class Plan:
    load: LoadResult
    allocations: list[Allocation]
    metrics: dict


def build_plan(load: LoadResult) -> Plan:
    allocations = allocate(load.flights, load.stands)
    violations = check_hard_rules(allocations)
    if violations:
        # Never serve an illegal plan. Failing loudly is better than a planner
        # trusting a stand that is double-booked.
        raise RuntimeError("Allocation broke a hard rule: " + "; ".join(violations))
    return Plan(load, allocations, compute_all(load, allocations))


def _iso(ts) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def allocation_to_dict(a: Allocation) -> dict:
    return {
        "flight_id": a.flight.flight_id,
        "aircraft_size": a.flight.aircraft_size,
        "arrival_time": _iso(a.flight.arrival),
        "departure_time": _iso(a.flight.departure),
        "status": a.status,
        "stand_id": a.stand.stand_id if a.stand else None,
        "stand_type": a.stand.stand_type if a.stand else None,
        "reason": a.reason,
    }


def issue_to_dict(i: DataIssue) -> dict:
    return {"file": i.file, "line": i.line, "action": i.action,
            "reasons": i.reasons, "row": i.raw}


def create_app(load: LoadResult | None = None) -> FastAPI:
    """Build the app. Tests pass their own LoadResult; normal runs read the CSVs."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.plan = build_plan(load if load is not None else load_all())
        yield

    app = FastAPI(title="Stand allocation", lifespan=lifespan)

    @app.get("/allocations")
    def get_allocations() -> list[dict]:
        return [allocation_to_dict(a) for a in app.state.plan.allocations]

    @app.get("/stands/{stand_id}")
    def get_stand(stand_id: str) -> dict:
        plan: Plan = app.state.plan
        stand = next((s for s in plan.load.stands if s.stand_id == stand_id.upper()), None)
        if stand is None:
            raise HTTPException(status_code=404, detail=f"Unknown stand '{stand_id}'")
        flights = sorted(
            (a for a in plan.allocations if a.stand and a.stand.stand_id == stand.stand_id),
            key=lambda a: a.flight.arrival,
        )
        return {
            "stand_id": stand.stand_id,
            "stand_type": stand.stand_type,
            "max_size": stand.max_size,
            "flights": [allocation_to_dict(a) for a in flights],
        }

    @app.get("/stands")
    def get_stands() -> list[dict]:
        return [vars(s) for s in app.state.plan.load.stands]

    @app.get("/metrics")
    def get_metrics() -> dict:
        return app.state.plan.metrics

    @app.get("/data-issues")
    def get_data_issues() -> list[dict]:
        return [issue_to_dict(i) for i in app.state.plan.load.issues]

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_INDEX)

    return app


app = create_app()
