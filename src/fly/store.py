"""JSON state files, shared by the agent, the web app and the Telegram bot."""

import json
import os
import tempfile
from pathlib import Path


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
