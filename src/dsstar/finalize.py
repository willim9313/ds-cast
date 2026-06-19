"""dsstar-finalize: deterministic best-effort selection + atomic promotion.

DS-STAR-PLAN §5: a non-`sufficient` termination must NOT masquerade as success.
This helper decides what to ship and copies it into outputs/<run-id>/ using
temp-then-rename so an interrupted promotion never leaves a half deliverable.

Subcommands:
  core   --run-id X --answer <prose.md>
         Select the source solution (current if termination_reason==sufficient,
         else the best non-superseded, exec-ok, highest-score history snapshot),
         promote solution.py + result.txt + artifacts/, and write answer.md
         (banner'd unverified when not sufficient) + manifest.json.
  promote --run-id X --src <file> --dest-name <name>
         Atomically copy one file into outputs/<run-id>/ and refresh manifest
         (used by /ds-research to promote report.md).
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

from .common import load_state, project_root, read_json, run_dir, write_json


def _outputs_dir(run_id: str) -> Path:
    return project_root() / "outputs" / run_id


def _atomic_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent), prefix=".tmp-")
    import os
    os.close(fd)
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)


def _atomic_copytree(src: Path, dest: Path) -> None:
    if not src.is_dir():
        return
    tmp = dest.parent / (".tmp-" + dest.name)
    if tmp.exists():
        shutil.rmtree(tmp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, tmp)
    if dest.exists():
        shutil.rmtree(dest)
    import os
    os.replace(tmp, dest)


def _select_source(run_id: str) -> dict:
    """Return {kind: 'current'|'snapshot', dir: Path, verified: bool, ...}."""
    state = load_state(run_id)
    rd = run_dir(run_id)
    reason = state.get("termination_reason")
    if reason == "sufficient":
        return {"kind": "current", "dir": rd, "verified": True,
                "reason": reason, "score": (read_json(rd / "verdict.json") or {}).get("score")}

    # best-effort: scan non-superseded, exec-ok snapshots, max score, tie -> latest
    candidates = []
    hroot = rd / "history"
    if hroot.is_dir():
        for d in hroot.iterdir():
            if not (d.is_dir() and d.name.startswith("round_")):
                continue
            meta = read_json(d / "meta.json", {}) or {}
            if meta.get("superseded"):
                continue
            if not meta.get("exec_ok"):
                continue
            if not (d / "solution.py").is_file():
                continue
            score = meta.get("score")
            score = float(score) if isinstance(score, (int, float)) else -1.0
            candidates.append((score, meta.get("iter", -1), d))
    if candidates:
        candidates.sort(key=lambda t: (t[0], t[1]))
        score, it, d = candidates[-1]
        return {"kind": "snapshot", "dir": d, "verified": False,
                "reason": reason, "score": score, "snapshot_iter": it}

    # nothing exec-ok: fall back to current solution, clearly unverified
    return {"kind": "current", "dir": rd, "verified": False,
            "reason": reason, "score": None}


def cmd_core(args: argparse.Namespace) -> int:
    run_id = args.run_id
    state = load_state(run_id)
    sel = _select_source(run_id)
    src = sel["dir"]
    out = _outputs_dir(run_id)
    out.mkdir(parents=True, exist_ok=True)

    # promote code + raw result + artifacts (artifacts always from live run dir)
    if (src / "solution.py").is_file():
        _atomic_copy(src / "solution.py", out / "solution.py")
    if (src / "result.txt").is_file():
        _atomic_copy(src / "result.txt", out / "result.txt")
    _atomic_copytree(run_dir(run_id) / "artifacts", out / "artifacts")

    prose = ""
    if args.answer and Path(args.answer).is_file():
        prose = Path(args.answer).read_text(encoding="utf-8").strip()

    verified = sel["verified"]
    reason = sel["reason"]
    banner = ""
    if not verified:
        banner = (
            "> ⚠️ **BEST-EFFORT / UNVERIFIED** — the loop terminated with "
            f"`termination_reason = {reason}`, not `sufficient`. This answer was "
            "selected from the best available snapshot and has NOT passed the "
            "verifier. Treat it as provisional.\n\n"
        )
    src_note = (f"_source: {sel['kind']}"
                + (f" round_{sel.get('snapshot_iter')}" if sel["kind"] == "snapshot" else "")
                + f", score={sel.get('score')}_\n\n")

    answer_md = (
        f"# Answer\n\n{banner}"
        f"**Query:** {state.get('query','')}\n\n"
        f"{src_note}"
        f"{prose if prose else '_(no prose summary supplied)_'}\n"
    )
    _atomic_write_text(out / "answer.md", answer_md)

    manifest = {
        "run_id": run_id,
        "query": state.get("query"),
        "mode": state.get("mode"),
        "status": "verified" if verified else "unverified",
        "termination_reason": reason,
        "iter": state.get("iter"),
        "source": sel["kind"],
        "source_round": sel.get("snapshot_iter"),
        "score": sel.get("score"),
        "trace": str(run_dir(run_id)),
    }
    write_json(out / "manifest.json", manifest)
    print(f"finalized -> {out/'answer.md'} "
          f"({'verified' if verified else 'UNVERIFIED:'+str(reason)}, "
          f"source={sel['kind']})")
    return 0


def _atomic_write_text(path: Path, data: str) -> None:
    import os
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    os.replace(tmp, path)


def cmd_promote(args: argparse.Namespace) -> int:
    run_id = args.run_id
    src = Path(args.src)
    if not src.is_file():
        print(f"src not found: {src}", file=sys.stderr)
        return 1
    out = _outputs_dir(run_id)
    _atomic_copy(src, out / args.dest_name)
    # refresh manifest minimally
    state = load_state(run_id)
    manifest = read_json(out / "manifest.json", {}) or {}
    manifest.update({
        "run_id": run_id,
        "query": state.get("query"),
        "mode": state.get("mode"),
        "termination_reason": state.get("termination_reason"),
        "trace": str(run_dir(run_id)),
    })
    manifest.setdefault("status", "verified"
                        if state.get("termination_reason") == "sufficient"
                        else "unverified")
    write_json(out / "manifest.json", manifest)
    print(f"promoted {src} -> {out/args.dest_name}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dsstar-finalize")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-id", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("core", parents=[common])
    pc.add_argument("--answer", default=None, help="path to prose answer markdown")
    pc.set_defaults(func=cmd_core)

    pp = sub.add_parser("promote", parents=[common])
    pp.add_argument("--src", required=True)
    pp.add_argument("--dest-name", required=True)
    pp.set_defaults(func=cmd_promote)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.run_id is None:
        from .common import resolve_run_id
        args.run_id = resolve_run_id()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
