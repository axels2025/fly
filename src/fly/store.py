"""JSON state files, shared by the agent, the web app and the Telegram bot."""

import json
import os
import tempfile
from pathlib import Path

# Search results belong to a class and party size. A fare for two in business says nothing about three in economy, so
# each combination of the main trip keeps its own files. Switching back finds the earlier results again.
SEARCH = {"scan_log", "scan_grid", "scan_checked", "best_fares", "cash_best", "cash_verified", "cash_queue", "cash_health",
          "cash_burst", "cash_sweep_last", "trip_alerts", "trip_watch", "trip_marks", "awards_latest", "unknown_seats",
          "round_trip_best", "best_case", "promo_best", "price_needed", "trip_detail_cache"}


def signature(cabin: str, adults: int, children: int = 0) -> str:
    """Folder name for a class and party. Empty for two adults in business, whose files stay where they always were."""
    s = f"{cabin}-{adults}-{children}"
    return "" if s == "business-2-0" else s


def locate(root: Path, name: str) -> Path:
    if name in SEARCH and (sig := read(root / "search_profile.json", {}).get("sig")):
        return root / "search" / sig / f"{name}.json"
    return root / f"{name}.json"


def read(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def write(path: Path, value) -> None:
    """Swap the new file in at once, so another program never reads half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(value, indent=1, default=str))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
