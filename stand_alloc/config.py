"""Every tunable setting lives here, so there is one place to look and change.

Nothing else in the codebase should hard-code a time, a buffer or a file path.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

# --- Planning window -------------------------------------------------------
# The day we plan, and the 6-hour window (UTC) the task asks for.
PLANNING_DATE = "2027-01-15"
WINDOW_START = datetime(2027, 1, 15, 6, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2027, 1, 15, 12, 0, tzinfo=timezone.utc)

# --- Hard rule: minimum gap between two aircraft on the same stand ---------
# Change this one number to change the buffer everywhere (allocator, checks,
# tests that use the default).
BUFFER_MINUTES = 15
BUFFER = timedelta(minutes=BUFFER_MINUTES)

# --- Domain vocabulary -----------------------------------------------------
# Rank of each size. An aircraft fits a stand when its rank <= the stand's rank.
SIZE_RANK = {"S": 1, "M": 2, "L": 3}
STAND_TYPES = ("PLB", "REMOTE")
PREFERRED_STAND_TYPE = "PLB"

# --- Files -----------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
STANDS_CSV = DATA_DIR / "stands.csv"
FLIGHTS_CSV = DATA_DIR / "flights.csv"

# --- Data generation -------------------------------------------------------
RANDOM_SEED = 42
