"""HTTP API over the allocation.

The plan is computed once at start-up from the CSV files and kept in memory.
A planner can then move flights by hand; every move is checked against the
hard rules and refused if it would break one. Moves live in memory only:
a restart (or POST /reset) goes back to the computed plan.
Run:  uvicorn stand_alloc.api:app --reload
"""

import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from stand_alloc import config
from stand_alloc.allocator import Allocation, allocate, check_hard_rules, move
from stand_alloc.loader import DataIssue, LoadResult, load_all
from stand_alloc.metrics import compute_all

STATIC_INDEX = config.PROJECT_ROOT / "static" / "index.html"


@dataclass
class Plan:
    load: LoadResult
    allocations: list[Allocation]
    metrics: dict
    computed: list[Allocation]  # the algorithm's plan, kept so /reset can restore it


def build_plan(load: LoadResult) -> Plan:
    allocations = allocate(load.flights, load.stands)
    violations = check_hard_rules(allocations)
    if violations:
        # Never serve an illegal plan. Failing loudly is better than a planner
        # trusting a stand that is double-booked.
        raise RuntimeError("Allocation broke a hard rule: " + "; ".join(violations))
    return Plan(load, allocations, compute_all(load, allocations), allocations)


def _iso(ts) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


class MoveRequest(BaseModel):
    stand_id: str | None  # None: take the flight off its stand


def allocation_to_dict(a: Allocation, computed: dict[str, str | None] | None = None) -> dict:
    stand_id = a.stand.stand_id if a.stand else None
    return {
        "flight_id": a.flight.flight_id,
        "aircraft_size": a.flight.aircraft_size,
        "arrival_time": _iso(a.flight.arrival),
        "departure_time": _iso(a.flight.departure),
        "status": a.status,
        "stand_id": a.stand.stand_id if a.stand else None,
        "stand_type": a.stand.stand_type if a.stand else None,
        "reason": a.reason,
        "moved": computed is not None and computed.get(a.flight.flight_id, stand_id) != stand_id,
    }


def _computed_stands(plan: Plan) -> dict[str, str | None]:
    return {a.flight.flight_id: a.stand.stand_id if a.stand else None for a in plan.computed}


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
    lock = threading.Lock()  # two planners moving at once must not lose a move

    def find_stand(plan: Plan, stand_id: str):
        stand = next((s for s in plan.load.stands if s.stand_id == stand_id.upper()), None)
        if stand is None:
            raise HTTPException(status_code=404, detail=f"Unknown stand '{stand_id}'")
        return stand

    def try_move(plan: Plan, flight_id: str, stand_id: str | None):
        stand = find_stand(plan, stand_id) if stand_id is not None else None
        try:
            candidate = move(plan.allocations, flight_id.upper(), stand)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Unknown flight '{flight_id}'")
        return candidate, check_hard_rules(candidate)

    @app.get("/allocations")
    def get_allocations() -> list[dict]:
        plan: Plan = app.state.plan
        computed = _computed_stands(plan)
        return [allocation_to_dict(a, computed) for a in plan.allocations]

    @app.get("/allocations/{flight_id}/options")
    def get_move_options(flight_id: str) -> list[dict]:
        """Every stand, and whether this flight could be moved there without breaking a rule."""
        plan: Plan = app.state.plan
        out = []
        for s in plan.load.stands:
            _, violations = try_move(plan, flight_id, s.stand_id)
            out.append({**vars(s), "allowed": not violations, "problems": violations})
        return out

    @app.post("/allocations/{flight_id}/move")
    def move_flight(flight_id: str, body: MoveRequest) -> dict:
        with lock:
            plan: Plan = app.state.plan
            candidate, violations = try_move(plan, flight_id, body.stand_id)
            if violations:
                # Refuse and leave the plan untouched: a planner must never be able
                # to create a double-booking or a too-small stand by hand.
                raise HTTPException(status_code=409, detail={
                    "message": "Move refused: it would break a hard rule.",
                    "problems": violations})
            app.state.plan = replace(plan, allocations=candidate,
                                     metrics=compute_all(plan.load, candidate))
        moved = next(a for a in candidate if a.flight.flight_id == flight_id.upper())
        return allocation_to_dict(moved, _computed_stands(plan))

    @app.post("/reset")
    def reset() -> dict:
        """Throw away every manual move and go back to the algorithm's plan."""
        with lock:
            plan: Plan = app.state.plan
            app.state.plan = replace(plan, allocations=plan.computed,
                                     metrics=compute_all(plan.load, plan.computed))
        return {"status": "reset"}

    @app.get("/stands/{stand_id}")
    def get_stand(stand_id: str) -> dict:
        plan: Plan = app.state.plan
        stand = find_stand(plan, stand_id)
        flights = sorted(
            (a for a in plan.allocations if a.stand and a.stand.stand_id == stand.stand_id),
            key=lambda a: a.flight.arrival,
        )
        return {
            "stand_id": stand.stand_id,
            "stand_type": stand.stand_type,
            "max_size": stand.max_size,
            "flights": [allocation_to_dict(a, _computed_stands(plan)) for a in flights],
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
