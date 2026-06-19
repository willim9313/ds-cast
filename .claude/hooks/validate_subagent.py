#!/usr/bin/env python3
"""SubagentStop hook — schema + iter-stamp gate for judgement artifacts.

Validates verdict.json / router.json *by file* (DS-STAR-PLAN §7: "only validate
the files, never bet on the transcript"). This deliberately does NOT depend on a
by-agent-type matcher (whose availability is flagged uncertain in §11).

Rule per judgement file (verdict.json, router.json):
  - absent                       -> nothing to check
  - present, iter <  state.iter  -> stale prior-round file -> ignore
  - present, iter == state.iter  -> MUST match schema, else block (force regen)
  - present, unparseable / iter missing / iter > state.iter -> block

Because a file is only "claimed for this round" when iter == state.iter, this
never false-blocks after analyzer/planner/debugger (whose runs leave the prior
round's judgement files stale).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import state as S  # noqa: E402


def _check_verdict(obj, it) -> str | None:
    if obj.get("value") not in {"sufficient", "insufficient"}:
        return "verdict.json 'value' must be 'sufficient' or 'insufficient'"
    if not isinstance(obj.get("feedback", ""), str):
        return "verdict.json 'feedback' must be a string"
    score = obj.get("score")
    if not (isinstance(score, (int, float)) and 0.0 <= float(score) <= 1.0):
        return "verdict.json 'score' must be a number in [0,1]"
    return None


def _check_router(obj, it) -> str | None:
    w = obj.get("w")
    ok = (w == "add_step") or isinstance(w, int) or (
        isinstance(w, str) and w.lstrip("-").isdigit())
    if not ok:
        return "router.json 'w' must be 'add_step' or an integer index"
    if not isinstance(obj.get("rationale", ""), str):
        return "router.json 'rationale' must be a string"
    return None


CHECKS = {"verdict.json": _check_verdict, "router.json": _check_router}


def _validate_file(rd: Path, name: str, it: int) -> str | None:
    path = rd / name
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8") if path.is_file() else ""
    if not raw.strip():
        return None
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return f"{name} is present but not valid JSON — rewrite it"
    fiter = obj.get("iter")
    if isinstance(fiter, int) and fiter < it:
        return None  # stale prior-round file, ignore
    if fiter != it:
        return (f"{name} has iter={fiter!r} but the current round is {it}; "
                f"rewrite it with \"iter\": {it}")
    return CHECKS[name](obj, it)


def main() -> int:
    try:
        json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        pass

    run_id = S.resolve_run_id()
    if not run_id:
        return 0
    st = S.load_state(run_id)
    if st is None or st.get("termination_reason"):
        return 0

    it = int(st.get("iter", 0))
    rd = S.run_dir(run_id)
    problems = [msg for name in CHECKS
                if (msg := _validate_file(rd, name, it)) is not None]
    if problems:
        reason = ("SubagentStop validation failed:\n- " + "\n- ".join(problems)
                  + "\nThe subagent must rewrite the file correctly (narrow Write).")
        print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
