"""Lightweight .env file loader (walks upward from cwd so Task 1 & 3 pick up root .env automatically)."""
from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(start_dir: str | Path | None = None) -> Path | None:
    """Load key=value pairs from the nearest .env file without overriding already-set env vars."""
    cur = Path(start_dir or Path.cwd()).resolve()
    for directory in (cur, *cur.parents):
        candidate = directory / ".env"
        if candidate.is_file():
            for raw_line in candidate.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    os.environ.setdefault(key, value)
            return candidate
    return None
