"""Shared deterministic primitives for the DS-CAST helper CLIs.

Pure stdlib. Every state-mutating action in DS-CAST funnels through these
helpers so that the LLM never hand-writes structural state (see DS-STAR-PLAN
§3/§4: "LLM only makes semantic judgements; everything that mutates state
structure is owned by deterministic scripts").
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

DSSTAR_DIR = ".dsstar"
RESULT_BYTE_CAP = 200_000  # hard cap on result.txt size
TAIL_BYTES = 4_000         # how much of result we echo back to the session


def project_root() -> Path:
    """Project root = nearest ancestor containing a .dsstar dir, else CWD."""
    cur = Path.cwd().resolve()
    for cand in (cur, *cur.parents):
        if (cand / DSSTAR_DIR).is_dir():
            return cand
    return cur


def runs_root() -> Path:
    return project_root() / DSSTAR_DIR / "runs"


def resolve_run_id() -> str:
    """run-id resolution: env DSSTAR_RUN_ID wins (headless sub-runs), else the
    interactive default in .dsstar/current_run (DS-STAR-PLAN §8)."""
    env = os.environ.get("DSSTAR_RUN_ID")
    if env:
        return env.strip()
    cr = project_root() / DSSTAR_DIR / "current_run"
    if cr.is_file():
        return cr.read_text(encoding="utf-8").strip()
    raise SystemExit(
        "no active run: set DSSTAR_RUN_ID or create one with `dsstar-state init`"
    )


def run_dir(run_id: str | None = None) -> Path:
    return runs_root() / (run_id or resolve_run_id())


# --------------------------------------------------------------------------- #
# atomic IO (write-temp-then-rename)
# --------------------------------------------------------------------------- #
def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".swap")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path: Path, obj: Any) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


# --------------------------------------------------------------------------- #
# state.json convenience
# --------------------------------------------------------------------------- #
def state_path(run_id: str | None = None) -> Path:
    return run_dir(run_id) / "state.json"


def load_state(run_id: str | None = None) -> dict:
    st = read_json(state_path(run_id))
    if st is None:
        raise SystemExit(f"state.json not found for run {run_id or '<current>'}")
    return st


def save_state(state: dict, run_id: str | None = None) -> None:
    write_json(state_path(run_id), state)
