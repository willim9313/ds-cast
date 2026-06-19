"""dsstar-plan: the only writer that *truncates* plan.md (the plan SSOT).

plan.md is the single source of truth for the plan p = [p0..pk]. Steps are
delimited by markdown headers of the form:

    ## Step <k>: <title>
    <body...>

Subcommands:
  truncate <l>   keep steps 0..l inclusive (atomic), snapshot the current round
                 into history/round_<iter>/ marked superseded, then truncate.
                 Caller passes l = w-1 for a backtrack to router index w
                 (DS-STAR-PLAN §1 index semantics).
  snapshot       snapshot the current round (NOT superseded) — used on the
                 add_step path so every round gets a history entry.
  show           print parsed step count.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

from .common import atomic_write, load_state, read_json, run_dir, write_json

STEP_RE = re.compile(r"^##\s+Step\s+(\d+)\b.*$", re.MULTILINE)


def parse_steps(text: str) -> list[tuple[int, str]]:
    """Return [(start_index_in_text, full_step_text), ...] in order."""
    matches = list(STEP_RE.finditer(text))
    steps: list[tuple[int, str]] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        steps.append((start, text[start:end]))
    return steps


def _snapshot(run_id: str | None, superseded: bool) -> Path:
    rd = run_dir(run_id)
    state = load_state(run_id)
    it = state["iter"]
    dest = rd / "history" / f"round_{it}"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("plan.md", "solution.py", "result.txt", "verdict.json",
                 "router.json"):
        src = rd / name
        if src.is_file():
            shutil.copy2(src, dest / name)
    verdict = read_json(rd / "verdict.json") or {}
    score = verdict.get("score")
    meta = {
        "iter": it,
        "exec_ok": bool(state.get("last_exec", {}).get("ok")),
        "score": score if isinstance(score, (int, float)) else None,
        "superseded": superseded,
        "verdict_value": verdict.get("value"),
    }
    write_json(dest / "meta.json", meta)
    return dest


def cmd_snapshot(args: argparse.Namespace) -> int:
    dest = _snapshot(args.run_id, superseded=args.superseded)
    print(str(dest))
    return 0


def cmd_truncate(args: argparse.Namespace) -> int:
    l = args.l
    rd = run_dir(args.run_id)
    plan_path = rd / "plan.md"
    text = plan_path.read_text(encoding="utf-8") if plan_path.is_file() else ""
    steps = parse_steps(text)
    if l < 0:
        print("truncate index must be >= 0", file=sys.stderr)
        return 1
    if l >= len(steps):
        print(f"nothing to truncate: l={l} but only {len(steps)} step(s)",
              file=sys.stderr)
        # still snapshot so the round is recorded
        _snapshot(args.run_id, superseded=True)
        return 0

    # snapshot the about-to-be-abandoned branch as superseded first
    _snapshot(args.run_id, superseded=True)

    head = text[: steps[l + 1][0]] if l + 1 < len(steps) else text
    atomic_write(plan_path, head.rstrip() + "\n")
    print(f"truncated plan.md to steps 0..{l} ({l + 1} step(s) kept)")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    rd = run_dir(args.run_id)
    plan_path = rd / "plan.md"
    text = plan_path.read_text(encoding="utf-8") if plan_path.is_file() else ""
    steps = parse_steps(text)
    print(f"{len(steps)} step(s)")
    for i, (_, body) in enumerate(steps):
        first = body.strip().splitlines()[0] if body.strip() else ""
        print(f"  [{i}] {first}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsstar-plan")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-id", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    pt = sub.add_parser("truncate", parents=[common])
    pt.add_argument("l", type=int, help="keep steps 0..l inclusive")
    pt.set_defaults(func=cmd_truncate)

    psn = sub.add_parser("snapshot", parents=[common])
    psn.add_argument("--superseded", action="store_true")
    psn.set_defaults(func=cmd_snapshot)

    psh = sub.add_parser("show", parents=[common])
    psh.set_defaults(func=cmd_show)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
