#!/usr/bin/env python3
"""Stop hook — deterministic loop gate for DS-CAST.

Guarantees (DS-STAR-PLAN §3):
  1. the turn does not end early while the loop is unfinished (block);
  2. the loop ALWAYS terminates — via a stall backstop that counts consecutive
     blocks since `iter` last advanced, so liveness never hinges on the LLM
     remembering to call `dsstar-state advance`.

It derives the decision PURELY from deterministic artifacts and NEVER reads the
advisory `status`. On release it records termination_reason.

This hook is pure stdlib and must not depend on the project's uv environment.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import state as S  # noqa: E402

OSC_N = 3  # consecutive-round window for oscillation signals


def _set_termination(run_id: str, reason: str) -> None:
    st = S.load_state(run_id)
    if st is None or st.get("termination_reason"):
        return
    st["termination_reason"] = reason
    S.atomic_write(S.run_dir(run_id) / "state.json",
                   json.dumps(st, ensure_ascii=False, indent=2) + "\n")


def _finalize_marker(run_id: str) -> bool:
    out = S.project_root() / "outputs" / run_id
    return (out / "answer.md").is_file() or (out / "report.md").is_file()


def _history_rounds(run_id: str) -> list[dict]:
    """Ordered per-round signals from history snapshots."""
    hroot = S.run_dir(run_id) / "history"
    rounds: list[dict] = []
    if not hroot.is_dir():
        return rounds
    dirs = sorted(
        (d for d in hroot.iterdir() if d.is_dir() and d.name.startswith("round_")),
        key=lambda d: int(d.name.split("_")[1]) if d.name.split("_")[1].isdigit() else -1,
    )
    for d in dirs:
        meta = S.read_json(d / "meta.json", {}) or {}
        router = S.read_json(d / "router.json", {}) or {}
        plan = d / "plan.md"
        phash = (hashlib.sha256(plan.read_bytes()).hexdigest()
                 if plan.is_file() else None)
        rounds.append({
            "iter": meta.get("iter"),
            "score": meta.get("score"),
            "w": router.get("w"),
            "plan_hash": phash,
            "superseded": meta.get("superseded", False),
        })
    return rounds


def _oscillating(rounds: list[dict]) -> bool:
    """Stall signals only (NOT literal equality). add_step repeats never count."""
    if len(rounds) < OSC_N:
        return False
    last = rounds[-OSC_N:]

    # (a) same backtrack index l for N consecutive rounds
    ws = [r["w"] for r in last]
    if all(isinstance(w, int) for w in ws) and len(set(ws)) == 1:
        return True
    # (string ints, defensively)
    def as_int(w):
        if isinstance(w, int):
            return w
        if isinstance(w, str) and w.lstrip("-").isdigit():
            return int(w)
        return None
    li = [as_int(w) for w in ws]
    if all(x is not None for x in li) and len(set(li)) == 1:
        return True

    # (b) verdict.score shows no improvement across the last N rounds
    scores = [r["score"] for r in rounds if isinstance(r["score"], (int, float))]
    if len(scores) >= OSC_N + 1:
        recent = scores[-OSC_N:]
        prior_best = max(scores[:-OSC_N])
        if max(recent) <= prior_best + 1e-9:
            return True

    # (c) plan.md hash unchanged across two consecutive rounds
    hashes = [r["plan_hash"] for r in rounds if r["plan_hash"]]
    if len(hashes) >= 2 and hashes[-1] == hashes[-2]:
        return True
    return False


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        payload = {}

    run_id = S.resolve_run_id()
    if not run_id:
        return 0  # not an active run → allow stop

    st = S.load_state(run_id)
    if st is None:
        return 0
    if st.get("termination_reason"):
        return 0  # already terminated → allow

    it = int(st.get("iter", 0))
    M = int(st.get("max_rounds_M", 10))

    # --- maintain stall backstop (consecutive blocks since iter advanced) ---
    stall = S.read_stall(run_id)
    if it > stall["last_seen_iter"]:
        stall_blocks = 0
        last_seen = it
    else:
        stall_blocks = stall["stall_blocks"] + 1
        last_seen = stall["last_seen_iter"]
    S.write_stall(run_id, last_seen, stall_blocks)

    # --- release conditions (any one) ---
    verdict = S.read_json(S.run_dir(run_id) / "verdict.json", {}) or {}
    verdict_sufficient = (verdict.get("iter") == it
                          and verdict.get("value") == "sufficient")

    if verdict_sufficient:
        _set_termination(run_id, "sufficient")
        return 0
    if _finalize_marker(run_id):
        return 0
    if it >= M:
        _set_termination(run_id, "max_rounds")
        return 0
    if _oscillating(_history_rounds(run_id)):
        _set_termination(run_id, "oscillation")
        return 0
    if stall_blocks >= 2 * M:
        _set_termination(run_id, "liveness_backstop")
        return 0

    # --- otherwise: block; the loop is not done ---
    reason = (
        f"DS-CAST loop is not finished (iter={it}/{M}, "
        f"verdict.value={verdict.get('value')!r} for iter={verdict.get('iter')}). "
        "Continue the loop: run ds-verifier on the current result; if insufficient, "
        "run ds-router, then dsstar-plan truncate / ds-planner / recode / dsstar-run, "
        "then `dsstar-state advance`. Do not hand-write iter/status. If you intend to "
        "stop and ask the user something, that is fine once a verdict is sufficient or "
        "you have finalized."
    )
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
