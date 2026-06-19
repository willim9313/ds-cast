"""Pure-stdlib state reader for DS-CAST hooks.

Hooks must NOT depend on the project's uv environment, so this is a small,
independent re-implementation of run-id resolution + atomic-ish reads. It only
*reads* run state and maintains the loop_controller's own backstop counter
(stall_blocks) — it never touches iter/status/plan.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

DSSTAR_DIR = ".dsstar"


def project_root() -> Path:
    cur = Path.cwd().resolve()
    for cand in (cur, *cur.parents):
        if (cand / DSSTAR_DIR).is_dir():
            return cand
    return cur


def resolve_run_id() -> str | None:
    """env DSSTAR_RUN_ID wins (headless sub-runs); else current_run; else None."""
    env = os.environ.get("DSSTAR_RUN_ID")
    if env:
        return env.strip()
    cr = project_root() / DSSTAR_DIR / "current_run"
    if cr.is_file():
        v = cr.read_text(encoding="utf-8").strip()
        return v or None
    return None


def run_dir(run_id: str) -> Path:
    return project_root() / DSSTAR_DIR / "runs" / run_id


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_state(run_id: str) -> dict | None:
    return read_json(run_dir(run_id) / "state.json")


# --- loop_controller backstop counter -------------------------------------- #
def read_stall(run_id: str) -> dict:
    """stall_blocks = consecutive blocks since iter last advanced (§3)."""
    d = read_json(run_dir(run_id) / "stall_blocks",
                  {"last_seen_iter": -1, "stall_blocks": 0})
    if not isinstance(d, dict):
        d = {"last_seen_iter": -1, "stall_blocks": 0}
    d.setdefault("last_seen_iter", -1)
    d.setdefault("stall_blocks", 0)
    return d


def write_stall(run_id: str, last_seen_iter: int, stall_blocks: int) -> None:
    atomic_write(
        run_dir(run_id) / "stall_blocks",
        json.dumps({"last_seen_iter": last_seen_iter,
                    "stall_blocks": stall_blocks}) + "\n",
    )
