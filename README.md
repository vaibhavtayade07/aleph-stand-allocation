# Stand allocation (Aleph take-home)

Assigns parked aircraft to airport stands for one 6-hour window (06:00–12:00 UTC, 2027-01-15),
without ever breaking the hard rules, and explains every decision: why a row was dropped,
why a flight got a given stand, why a flight got no stand.

**Video walkthrough (1 min):** the problem first, then how the system solves it.

[![Watch the 1-minute explainer](docs/explainer-poster.jpg)](docs/stand-allocation-explainer.mp4)

---

## 1. What I built

```
data/stands.csv, data/flights.csv       input (generated, committed)
        │
stand_alloc/loader.py      read + check every row → valid Stands/Flights + DataIssues
        │
stand_alloc/allocator.py   greedy assignment → one Allocation per flight
                           + check_hard_rules(): independent re-check of the 3 rules
        │
stand_alloc/metrics.py     6 metrics, each with its own description + scope
        │
stand_alloc/api.py         FastAPI; builds the plan once at start-up, serves JSON,
                           accepts manual moves (each re-checked by check_hard_rules)
static/index.html          one-page view: timeline per stand, unassigned, data issues, move a flight by hand
```

| File | Job |
|---|---|
| `stand_alloc/config.py` | **Every setting**: planning window, `BUFFER_MINUTES = 15`, size ranks, file paths, seed |
| `stand_alloc/generate_data.py` | Seeded generator for both CSVs (same bytes every run) |
| `stand_alloc/loader.py` | Parsing and validation; fix-or-drop policy |
| `stand_alloc/allocator.py` | Allocation and the hard-rule checker |
| `stand_alloc/metrics.py` | Metrics |
| `stand_alloc/api.py` | HTTP API |
| `tests/` | pytest (40 tests) |

Safety net: at start-up the API runs `check_hard_rules()` on the plan and **refuses to start**
if any rule is broken. A wrong plan that looks right is worse than no plan.

## 2. How to run it

Python 3.10+ (developed on 3.12).

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python -m stand_alloc.generate_data          # (re)writes data/stands.csv and data/flights.csv
uvicorn stand_alloc.api:app --reload         # API on http://127.0.0.1:8000
pytest                                       # run the tests
```

Open http://127.0.0.1:8000/ for the page or http://127.0.0.1:8000/docs for the Swagger UI.

To change the buffer, edit `BUFFER_MINUTES` in `stand_alloc/config.py` and restart the API.

## 3. Inputs

Both files come from `generate_data.py` (seed 42). Running it again gives the same bytes; a test checks this.

**`stands.csv`**: 14 stands.

| Type | L | M | S | Total |
|---|---|---|---|---|
| PLB | C01, C02 | C03, C04 | C05 | 5 |
| REMOTE | R01, R02, R08 | R03, R04, R05, R07, R09 | R06 | 9 |

*Why:* PLB is the scarce resource. 5 PLB stands is about a third of capacity, so at the morning
peak (14 aircraft on the ground at 06:55) most flights cannot get a bridge, and the
"prefer PLB" logic has real choices to make. Remote stands are cheap to build, so there are more of them.
Only 2 PLB stands take L aircraft, which makes size matter as well.
(My first try had only 6 remote stands and left 30% of flights unassigned. That was too harsh to be a
useful test of the PLB preference, so I added 3 remote stands.)

**`flights.csv`**: 50 rows: 40 generated valid flights plus 10 hand-written problem rows.

| Choice | Value | Why |
|---|---|---|
| Flights | 40 valid | About 7 per hour. Busy enough to fill the stands at the peak, small enough to check by eye |
| Size mix | S 30%, M 50%, L 20% (actual: 15 S, 21 M, 6 L, fixed rows included) | Mostly narrow-body, typical for a mid-size airport |
| Ground time | S 35–60 min, M 45–90 min, L 75–150 min | Bigger aircraft take longer to turn around |
| Arrival spread | 45% in a morning bank 06:00–09:00, the rest spread over 06:00–11:45 | Real airports have banks. The peak is what stresses the plan |
| Rounding | 5 minutes | Real schedules use round times |

Columns are as in the brief: `flight_id, aircraft_size, arrival_time, departure_time` (ISO-8601, UTC).
A flight may depart after 12:00 (it arrived inside the window, so we still plan it).

## 4. Data issues

Policy: **fix** a row only when the intent is clear and nothing is invented. Otherwise **drop** it.
Every fix and every drop becomes a `DataIssue` with the file, line number, the raw row and a plain-English
reason, served at `GET /data-issues`. All problems in a row are listed, not just the first one.
A test checks that `rows read == kept + dropped`, so no row is skipped silently.

| # | Problem (example line) | Action | Reason shown |
|---|---|---|---|
| 1 | Departure before arrival (`CZ411`) | drop | `departure is before arrival` |
| 2 | Departure equals arrival (`HV640`) | drop | `departure equals arrival (zero ground time)` |
| 3 | Unknown size `XL` (`DL902`) | drop | `aircraft_size 'XL' is not one of S, M, L` |
| 4 | Missing arrival time (`EV318`) | drop | `arrival_time is missing` |
| 5 | Time that cannot be parsed, `2027-01-15 7.45` (`FR207`) | drop | `arrival_time: '…' is not a valid ISO-8601 time` |
| 6 | Arrival outside 06:00–12:00 (`GA550`, 13:10) | drop | `arrival 13:10 UTC is outside the planning window 06:00-12:00` |
| 7 | Missing `flight_id` | drop | `flight_id is missing` |
| 8 | Duplicate `flight_id` with different times | drop the later row | `duplicate flight_id; already accepted from line N` |
| 9 | Size ` m ` (lowercase, spaces) (`KL318`) | **fix** → `M` | `aircraft_size ' m ' normalised to 'M'` |
| 10 | Timestamp without a timezone (`LO129`) | **fix**, assume UTC | `… had no timezone; assumed UTC` |
| – | Timestamp with a non-UTC offset (not in the data; tested) | **fix**, convert | `… converted to UTC` |
| – | Missing required column (whole file) | stop with `SchemaError` | names the missing column |

`stands.csv` gets the same treatment (unknown type or size, duplicate id → dropped with a reason).

Why drop rather than guess: a guessed arrival time could put an aircraft on a stand that is really
busy. A planner can fix the source row and re-run. A wrong guess would go unnoticed.

## 5. How allocation works

**Greedy, in arrival order** (`allocator.py`):

1. Sort flights by arrival (ties: bigger aircraft first, then `flight_id`, so results are deterministic).
2. For each flight, collect the stands it fits on (size rank ≤ stand rank) that are free:
   no aircraft yet, or the last one left at least `BUFFER` before this arrival.
3. Choose by **PLB before REMOTE → smallest stand that fits → stand_id**.
   Picking the smallest stand keeps L stands free for L aircraft.
4. If no stand is free, the flight is **unassigned**, with the reason and the earliest time a fitting
   stand frees up (e.g. `all 14 stands that fit size S are occupied at 07:00 (incl. 15-min buffer);
   earliest one free is C05 at 07:10`).

Each assigned flight also says *why* it got that kind of stand (e.g. `remote: every PLB stand that fits was occupied`).

Since flights are placed in arrival order, the last aircraft placed on a stand is also the one that
leaves it last. So "is this stand free?" only needs one comparison per stand. Speed is O(flights × stands).

**Why this method:** it is easy to explain to a planner, line by line ("it went remote because C01–C04
were busy at 07:05"). It is deterministic and fast. It never breaks a hard rule by construction, and
`check_hard_rules` verifies that independently. For 40 flights it does well: 39/42 assigned, and the
3 unassigned flights arrive during the 06:55–07:05 peak, when 14 aircraft want 14 stands and the
buffer makes that impossible.

**Where it falls short:** it decides each flight once and never looks ahead.

> *Example it handles badly* (pinned by `test_known_weakness_long_early_flight_blocks_the_bridge`):
> one PLB stand C01 and one remote stand R01, all M.
> A arrives 06:00 and stays until 11:00. B is 06:10–07:00. C is 07:30–08:30.
> Greedy gives C01 to A because A arrives first. B and C go remote. **1 flight on PLB.**
> Putting A on R01 lets B and C both use C01. **2 flights on PLB.**

It also counts PLB use per flight, not per passenger, and it cannot "bump" an already-placed
flight to make room for an unassigned one. An optimiser (interval scheduling as a min-cost flow
or a small ILP) fixes both. It is listed under "next".

## 6. Outputs and metrics

### Endpoints

| Endpoint | Returns |
|---|---|
| `GET /allocations` | Every valid flight: times, size, `status` (`assigned`/`unassigned`), `stand_id`, `stand_type`, `reason` |
| `GET /stands/{stand_id}` | The stand and its flights in arrival order. 404 if unknown. Case-insensitive |
| `GET /stands` | All valid stands (used by the page) |
| `GET /metrics` | The metrics below plus the settings used (buffer, window) |
| `GET /data-issues` | Every fixed or dropped row: file, line, action, reasons, raw row |
| `GET /allocations/{flight_id}/options` | Every stand, with `allowed` and the rule problems a move there would cause |
| `POST /allocations/{flight_id}/move` | Body `{"stand_id": "R02"}` (or `null` to take it off its stand). Applied only if `check_hard_rules` passes on the whole new plan; otherwise **409** with the problems and the plan is unchanged. Metrics are recomputed. Moved flights show `"moved": true` |
| `POST /reset` | Drop all manual moves and return to the computed plan |
| `GET /` | The one-page view |

**Manual moves** are for a planner who knows something the algorithm does not (an airline asking for
a bridge, a stand closed for works). The same hard-rule checker that guards start-up guards every
move, so a planner cannot create a double-booking, skip the buffer or use a stand that is too small.
Moves are kept in memory only: a restart, or `POST /reset`, goes back to the computed plan.

### Metrics

"Valid flights" means rows that passed the checks, including fixed rows. All of them arrive
06:00–12:00 UTC, because the loader drops any that do not. Each metric repeats its description
and scope in the JSON.

| Metric | What it measures | Flights / time covered | Why a planner cares | Current value |
|---|---|---|---|---|
| `assignment_rate` | % of valid flights that got a stand | All valid flights arriving 06:00–12:00 | Unassigned aircraft means holding on a taxiway or a diversion. This is the first number to look at | 39/42 = 92.9% |
| `plb_share` | % of flights on a PLB stand (also % of *assigned* flights) | All valid flights; `of_assigned_pct` covers only assigned ones | Bridges mean happier passengers, faster boarding and no bus costs | 42.9% (46.2% of assigned) |
| `unassigned` | Count and list with reasons | All valid flights | Tells the planner exactly which flights need manual action, and when a stand frees up | 3 |
| `stand_utilisation` | % of the 6 h each stand (and each type) has an aircraft on it. The buffer is not counted | Assigned flights, time clipped to 06:00–12:00 | Idle PLBs mean wasted premium capacity. Very busy stands mean no slack for delays | PLB 60.8%, remote 38.1% |
| `peak_ground_demand` | Most aircraft on the ground at one moment, and when, compared with the stand count | All valid flights (assigned or not), whole ground time | Shows whether a shortage is a real capacity problem or a planning problem. A lower bound, because it ignores the buffer and sizes | 14 at 06:55 vs 14 stands |
| `data_quality` | Rows read / kept unchanged / fixed / dropped | Every row of `flights.csv` (and stands dropped) | Shows how far to trust the plan. Lots of dropped rows means flights may be missing from it | 50 / 40 / 2 / 8 |

## 7. Assumptions

| Assumption | What goes wrong if it is false |
|---|---|
| Only flights **arriving** 06:00–12:00 are planned. Others are dropped with a reason | An aircraft that arrived at 05:30 and is still parked at 06:00 is invisible, so its stand looks free and could be double-booked in reality. The fix is to load "already on stand" flights as fixed pre-assignments |
| Flights may **depart after 12:00**, and they hold the stand until departure | If the stand were really released at 12:00, we would be too careful (no rule broken) |
| Timestamps with no timezone are **UTC** | If they were local time (e.g. UTC+1), the fixed flights would be an hour off and could clash in reality. They are flagged as `fixed`, so a planner can check them |
| Duplicate `flight_id`: **first row wins** | If the later row was the correction, we planned the old times. The issue names both lines so a planner can tell |
| The buffer applies between **any** two aircraft on a stand, whatever their size, and not before the first one | If the buffer depended on size (bigger aircraft need longer), small-after-large changes would be too tight |
| Schedule times are **exact** (no delays) | Real delays break the plan. The buffer is the only slack |
| Stands are **independent** (no neighbour restrictions, e.g. an L on C01 blocking C02) | Real airports have such rules. The plan could be illegal there |
| "Use PLB as much as possible" means **count of flights**, not passengers or aircraft size | A planner valuing passengers would prefer L aircraft on bridges, and the greedy order does not do that |
| Unassigned flights are **reported, not forced** anywhere (no towing, no stand splitting) | Matches the brief. In real operations a planner would tow or hold |
| Size, type and stand IDs are case-insensitive and whitespace is trimmed | Very low risk: a real ID that differs only in case would merge |
| Departure equal to arrival is invalid | A real zero-minute stop does not exist. If the feed uses it for "unknown", those flights are lost and logged |

## 8. Use of AI



**Tools:** Claude Code (Anthropic, model Claude Opus 5.5) in the Claude desktop app.
The explainer video in `docs/` was also made with AI: Claude Code wrote the script and built it with
HyperFrames (HTML rendered to video) from the app's real output; the voiceover was generated locally
with VoiceStudio (OmniVoice), and the background music came from the HeyGen catalog. 

**What it was used for** : reading the brief. Proposing the structure (one file per concern,
settings in `config.py`). Writing the first version of every file: generator, loader, allocator,
metrics, API, HTML page, tests and this README draft. It also ran the tests and opened the page
in a browser to check that it rendered.

**What the AI got wrong or changed along the way** :
- Its first data set (11 stands, 45 flights) left 30% of flights unassigned, which made the PLB
  preference almost meaningless. It was tuned to 14 stands and 40 flights (3 unassigned).
- The first allocator tracked "stand never used" with a `datetime.min` sentinel plus a separate set,
  which was confusing. It was simplified to a single `free_from` dict.
- One test checked for "5 different kinds of bad row" by splitting reason strings on `'` and `:`.
  That was fragile, and it was replaced with a direct distinctness check.
- The first version of the page was hard to read: raw timestamps, field names like `flight_id`,
  no legend, and reasons shown only for unassigned flights. In a later session it was reworked:
  a "how to read this page" box, plain-language summary cards, the buffer drawn on the timeline,
  a marker at the busiest moment, unassigned flights shown on the timeline, a click-for-reason
  panel, and data issues reworded for display. The API's issue text was left unchanged because
  the tests pin it.
- When the manual-move feature was added, the AI caught its own risks while building it: two moves
  at the same moment could lose one (fixed with a lock), and a move could break a hard rule (every
  move now re-runs `check_hard_rules` on the whole plan and is refused with 409 if it fails).

**What I reviewed / rewrote myself:**
- I did not write the code myself; I directed and checked it. I ran the tests and the API and used
  the page as a planner would. I found it hard to understand and had it reworked (legend,
  plain-language summary, click-for-reason panel). I then flagged that the data-issues table still
  read like code, which led to showing short times and plain reasons.
- I noticed the tool was view-only: a planner could not override a decision. I decided to add
  manual moves, with the rule that a move must never break a hard rule. Every move is re-checked by
  `check_hard_rules` and refused if it would. Moves are kept in memory only.
- I tested the plan by hand with the move feature. For each flight with no stand I read its size
  and ground time in the details panel, found the stands big enough for it, and tried moving the
  flights on those stands to make room. Moving KL100 (M, 06:55–08:00) onto R04 only pushed BQ162
  (M, 06:25–07:25) off, and BQ162 could not go to R07, which looks free later in the morning but
  has BQ125 on it from 06:35 to 07:25. Conclusion: at the 06:55–07:05 peak there are not enough
  stands, so a manual move only changes which flight waits; it cannot fix the shortage.
- Follow-up call: the 3 unassigned flights are a capacity problem at 06:55 (14 aircraft, 14 stands,
  plus the 15-min buffer), not an allocator bug. Greedy was chosen because it is easy to explain;
  section 5 shows where it loses PLB use, and section 9 how an ILP would fix that.

## 9. What I would do next with 1 more day

1. **A better allocator for PLB use.** Model each stand type as interval scheduling and solve it
   with a small ILP (e.g. OR-Tools / PuLP): maximise assigned flights first, then PLB flights. Keep
   greedy as a fast fallback and compare the two in `/metrics`.
2. **Repair pass for unassigned flights.** Try moving one already-placed flight to another free
   stand to make room (a local search). This alone fixes the weakness example in section 5.
3. **Aircraft already on stand at 06:00** as fixed pre-assignments, so the plan stays correct at the window start.
4. `POST /reallocate?buffer_minutes=` to try a different buffer without a restart. Upload new CSVs.
5. Per-size buffers and stand-adjacency rules, if the airport has them.
6. Property-based tests (Hypothesis): random schedules must never produce a hard-rule violation.
