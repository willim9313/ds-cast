"""dsstar-run: deterministically execute the current solution.py.

- runs `solution.py` with the active interpreter (so it has the uv env deps);
- captures the FULL stdout+stderr into result.txt (capped), updates last_exec;
- echoes only a tail back to the session (keeps Coder context small);
- on failure increments debug_attempts (per-iter); when it reaches
  max_debug_attempts it returns a "budget exhausted" signal so the control
  flow can mark the round debug_failed (DS-STAR-PLAN §7).

Result capture is therefore deterministic — no PostToolUse scraping needed.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .common import (
    RESULT_BYTE_CAP,
    TAIL_BYTES,
    atomic_write,
    load_state,
    run_dir,
    save_state,
)


def _read_int(p: Path, default: int = 0) -> int:
    try:
        return int(p.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return default


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dsstar-run")
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--script", default="solution.py",
                    help="script name within the run dir")
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args(argv)

    rd = run_dir(args.run_id)
    state = load_state(args.run_id)
    script = rd / args.script
    if not script.is_file():
        print(f"no {args.script} in {rd}", file=sys.stderr)
        return 2

    out_dir = rd / "artifacts"
    out_dir.mkdir(parents=True, exist_ok=True)

    import os
    env = dict(os.environ)
    env["DSSTAR_OUT"] = str(out_dir)        # where solution.py drops artifacts
    env["DSSTAR_RUN_DIR"] = str(rd)
    env.setdefault("MPLBACKEND", "Agg")     # headless plotting

    try:
        proc = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(rd.parent.parent.parent),  # project root
            env=env,
            capture_output=True,
            text=True,
            timeout=args.timeout,
        )
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as e:
        stdout = e.stdout or ""
        stderr = (e.stderr or "") + f"\n[dsstar-run] TIMEOUT after {args.timeout}s"
        code = 124
        timed_out = True

    body = (
        f"$ python {args.script}\n"
        f"--- STDOUT ---\n{stdout}\n"
        f"--- STDERR ---\n{stderr}\n"
        f"--- EXIT {code} ---\n"
    )
    if len(body.encode("utf-8")) > RESULT_BYTE_CAP:
        enc = body.encode("utf-8")
        head = enc[: RESULT_BYTE_CAP // 2].decode("utf-8", "ignore")
        tail = enc[-RESULT_BYTE_CAP // 2:].decode("utf-8", "ignore")
        body = head + "\n... [TRUNCATED by dsstar-run byte cap] ...\n" + tail
    atomic_write(rd / "result.txt", body)

    ok = (code == 0) and not timed_out
    state["last_exec"] = {
        "ok": ok,
        "exit_code": code,
        "stderr_tail": stderr[-1000:],
    }
    save_state(state, args.run_id)

    # debug budget accounting (per iter; reset by dsstar-state advance)
    da_path = rd / "debug_attempts"
    exhausted = False
    if not ok:
        attempts = _read_int(da_path) + 1
        da_path.write_text(f"{attempts}\n", encoding="utf-8")
        if attempts >= state.get("max_debug_attempts", 3):
            exhausted = True

    # tail back to the session only
    tail = body.encode("utf-8")[-TAIL_BYTES:].decode("utf-8", "ignore")
    print(tail)
    print(f"\n[dsstar-run] exec_ok={ok} exit={code} "
          f"(full output in result.txt, {len(body)} bytes)")
    if not ok:
        print(f"[dsstar-run] debug_attempts={_read_int(da_path)}/"
              f"{state.get('max_debug_attempts', 3)}")
    if exhausted:
        print("[dsstar-run] BUDGET_EXHAUSTED: max_debug_attempts reached -> "
              "mark this round debug_failed and hand to router/abort")
        return 3
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
