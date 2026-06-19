---
name: ds-finalize
description: Finalize a DS-CAST core run — select the right solution (verified or best-effort), write a human answer, and atomically promote deliverables into outputs/<run>/. Used at the end of /ds-star or to finalize a stalled run.
---

# /ds-finalize — promote the answer

Turn a completed (or stalled) core run into durable deliverables in
`outputs/<run-id>/`. Selection and promotion are **deterministic** — the helper
picks the source so you cannot accidentally ship a half-built solution.

Let `RUN` = arg or `.dsstar/current_run`; `RD = .dsstar/runs/$RUN`.

1. **Inspect termination:** `uv run dsstar-state show --run-id $RUN` and read
   `termination_reason`.
   - `sufficient` → the current solution is verified; you'll ship it.
   - `max_rounds` / `oscillation` / `debug_failed` / `liveness_backstop` → the
     answer is **best-effort/unverified**; the helper will pick the best
     non-superseded, exec-ok, highest-score snapshot from `history/`.
2. **Write the prose answer** to a temp file, e.g. `$RD/answer_prose.md`:
   read the chosen result (`result.txt`, and for unverified runs the selected
   `history/round_*/result.txt`) and write a clear, concise answer to the user's
   query — the actual numbers/findings, not a description of the process. If the
   run is unverified, say what is uncertain and why.
3. **Promote atomically:**
   `uv run dsstar-finalize core --run-id $RUN --answer $RD/answer_prose.md`
   This selects the source, copies `solution.py` + `result.txt` + `artifacts/`
   into `outputs/$RUN/`, writes `answer.md` (with an UNVERIFIED banner when not
   sufficient) and `manifest.json` — all temp-then-rename.
4. **Report** to the user: the answer, where it lives (`outputs/$RUN/answer.md`),
   and — if unverified — that it did not pass the verifier and why.

Do not edit `outputs/` files by hand after promotion; re-run the helper if needed.
