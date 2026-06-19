"""dsstar-state: the *only* writer of iter / status / termination_reason.

Subcommands (DS-STAR-PLAN §7):
  init                 create a run directory + state.json (with budget caps)
  advance              iter++ (refuses unless current iter has a valid verdict);
                       resets debug_attempts
  set-phase <p>        write the advisory-only `status` field
  set-termination <r>  write termination_reason
  merge-descriptions   aggregate descriptions/d_*.md into state.descriptions[]
  subq-next            research: next sub-question + fresh/resume cursor (B2),
                       derived from per-sub-run artifacts (iter>=1 = real work)
  show                 print state.json (diagnostics)

The main session is forbidden from hand-writing iter/status/termination/plan.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from .common import (
    DSSTAR_DIR,
    load_state,
    project_root,
    read_json,
    resolve_run_id,
    run_dir,
    save_state,
    write_json,
)

VALID_TERMINATION = {
    "sufficient",
    "max_rounds",
    "oscillation",
    "debug_failed",
    "liveness_backstop",
    "abort",
    # research fan-out: a sub-run that could not run because the shared usage
    # window was exhausted. Distinct from a real loop outcome so the sequential
    # orchestrator can resume it (fresh or from its iter) in the next window.
    "aborted_quota",
}


def _verdict_valid_for_iter(rd: Path, it: int) -> bool:
    v = read_json(rd / "verdict.json")
    return bool(v) and v.get("iter") == it and v.get("value") in {
        "sufficient",
        "insufficient",
    }


def cmd_init(args: argparse.Namespace) -> int:
    run_id = args.run_id or f"run-{uuid.uuid4().hex[:12]}"
    rd = run_dir(run_id)
    if rd.exists() and not args.force:
        print(f"run {run_id} already exists (use --force)", file=sys.stderr)
        return 1
    (rd / "descriptions").mkdir(parents=True, exist_ok=True)
    (rd / "history").mkdir(parents=True, exist_ok=True)
    (rd / "artifacts").mkdir(parents=True, exist_ok=True)

    state = {
        "run_id": run_id,
        "query": args.query,
        "mode": args.mode,
        "max_rounds_M": args.max_rounds,
        "max_subq": args.max_subq,
        "max_refine_K": args.max_refine,
        "max_debug_attempts": args.max_debug,
        "iter": 0,
        "status": "init",
        "descriptions": [],
        "termination_reason": None,
        "last_exec": {"ok": None, "exit_code": None, "stderr_tail": ""},
    }
    save_state(state, run_id)
    # seed empty SSOT files
    (rd / "plan.md").write_text("", encoding="utf-8")
    (rd / "debug_attempts").write_text("0\n", encoding="utf-8")

    # current_run is only the interactive default; headless sub-runs use env.
    if not args.no_current:
        (project_root() / DSSTAR_DIR / "current_run").write_text(
            run_id + "\n", encoding="utf-8"
        )
    print(run_id)
    return 0


def cmd_advance(args: argparse.Namespace) -> int:
    state = load_state(args.run_id)
    rd = run_dir(args.run_id)
    it = state["iter"]
    if not _verdict_valid_for_iter(rd, it):
        print(
            f"refusing to advance: no valid verdict.json for iter={it} "
            "(prevents faking iter to hit max_rounds)",
            file=sys.stderr,
        )
        return 2
    state["iter"] = it + 1
    save_state(state, args.run_id)
    # debug_attempts resets on iter advance (DS-STAR-PLAN §4)
    (rd / "debug_attempts").write_text("0\n", encoding="utf-8")
    print(state["iter"])
    return 0


def cmd_set_phase(args: argparse.Namespace) -> int:
    state = load_state(args.run_id)
    state["status"] = args.phase
    save_state(state, args.run_id)
    return 0


def cmd_set_termination(args: argparse.Namespace) -> int:
    if args.reason not in VALID_TERMINATION:
        print(f"invalid reason {args.reason!r}; one of {sorted(VALID_TERMINATION)}",
              file=sys.stderr)
        return 1
    state = load_state(args.run_id)
    state["termination_reason"] = args.reason
    save_state(state, args.run_id)
    return 0


def cmd_merge_descriptions(args: argparse.Namespace) -> int:
    """Aggregate analyzer outputs after the parallel fan-out returns, avoiding
    the race of analyzers writing state.json concurrently (DS-STAR-PLAN §6)."""
    state = load_state(args.run_id)
    rd = run_dir(args.run_id)
    descs = []
    for f in sorted((rd / "descriptions").glob("d_*.md")):
        descs.append({"file": f.name, "text": f.read_text(encoding="utf-8")})
    state["descriptions"] = descs
    save_state(state, args.run_id)
    print(f"merged {len(descs)} description(s)")
    return 0


def _subq_status(parent_run_id: str, sq_id: str) -> tuple[str, int]:
    """Derive a sub-question's progress PURELY from artifacts (DS-CAST §3).

    Returns (status, iter) where status is one of:
      - "done":   finalized — outputs/<subrun>/answer.md exists AND iter>=1 AND
                  termination_reason is set. (The iter>=1 gate is what stops a
                  quota-killed sub-run, which dies at iter=0, from ever being
                  mistaken for completed.)
      - "resume": real progress banked (iter>=1) but not finalized → continue
                  from this iter, do NOT re-init.
      - "fresh":  not started or never advanced (no state, or iter==0).
    """
    subrun = f"{parent_run_id}-{sq_id}"
    sub_state = read_json(run_dir(subrun) / "state.json")
    answer = (project_root() / "outputs" / subrun / "answer.md").is_file()
    if not sub_state:
        return ("fresh", 0)
    it = int(sub_state.get("iter", 0))
    term = sub_state.get("termination_reason")
    if answer and it >= 1 and term:
        return ("done", it)
    if it >= 1:
        return ("resume", it)
    return ("fresh", it)


def cmd_subq_next(args: argparse.Namespace) -> int:
    """B2 cursor: report the next sub-question to work on for a research run,
    and whether to start fresh or resume — derived from artifacts, then mirrored
    into state.subq_progress (advisory, like `status`). Drives the sequential,
    resumable fan-out in /ds-research Phase 2."""
    run_id = args.run_id or resolve_run_id()
    sq = read_json(run_dir(run_id) / "subquestions.json")
    if not sq or not sq.get("subquestions"):
        print(json.dumps({"error": "no subquestions.json for this run"}))
        return 1
    items = sq["subquestions"]
    done: list[str] = []
    pending: list[str] = []
    nxt: dict | None = None
    for it in items:
        sid = it["id"]
        status, riter = _subq_status(run_id, sid)
        if status == "done":
            done.append(sid)
            continue
        pending.append(sid)
        if nxt is None:
            nxt = {
                "id": sid,
                "subrun": f"{run_id}-{sid}",
                "action": "resume" if status == "resume" else "fresh",
                "resume_iter": riter,
                "question": it.get("question", ""),
            }
    # mirror the cursor into research state (advisory; authoritative source is
    # always the per-sub-run artifacts above).
    state = load_state(run_id)
    state["subq_progress"] = {
        "total": len(items),
        "done": done,
        "pending": pending,
        "current": nxt["id"] if nxt else None,
    }
    save_state(state, run_id)
    if nxt is None:
        print(json.dumps({"all_done": True, "total": len(items), "done": done},
                         ensure_ascii=False))
        return 0
    print(json.dumps({"all_done": False, "total": len(items), "done": done,
                      "pending": pending, "next": nxt}, ensure_ascii=False))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    print(json.dumps(load_state(args.run_id), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsstar-state")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-id", default=None, help="defaults to active run")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("init", parents=[common])
    pi.add_argument("--query", required=True)
    pi.add_argument("--mode", choices=["core", "research"], default="core")
    pi.add_argument("--max-rounds", type=int, default=10, dest="max_rounds")
    pi.add_argument("--max-subq", type=int, default=8, dest="max_subq")
    pi.add_argument("--max-refine", type=int, default=3, dest="max_refine")
    pi.add_argument("--max-debug", type=int, default=3, dest="max_debug")
    pi.add_argument("--no-current", action="store_true",
                    help="do not write .dsstar/current_run (headless sub-runs)")
    pi.add_argument("--force", action="store_true")
    pi.set_defaults(func=cmd_init)

    pa = sub.add_parser("advance", parents=[common])
    pa.set_defaults(func=cmd_advance)

    ps = sub.add_parser("set-phase", parents=[common])
    ps.add_argument("phase")
    ps.set_defaults(func=cmd_set_phase)

    pt = sub.add_parser("set-termination", parents=[common])
    pt.add_argument("reason")
    pt.set_defaults(func=cmd_set_termination)

    pm = sub.add_parser("merge-descriptions", parents=[common])
    pm.set_defaults(func=cmd_merge_descriptions)

    pn = sub.add_parser("subq-next", parents=[common],
                        help="research: next sub-question + fresh/resume cursor")
    pn.set_defaults(func=cmd_subq_next)

    psh = sub.add_parser("show", parents=[common])
    psh.set_defaults(func=cmd_show)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
