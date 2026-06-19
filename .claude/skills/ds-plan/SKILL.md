---
name: ds-plan
description: Thin launcher that runs the ds-planner subagent to (re)generate the plan for the active DS-CAST run, injecting the latest verifier feedback. Used by /ds-star internally and available for a manual replan.
---

# /ds-plan — launch the Planner

Thin wrapper around the `ds-planner` subagent (kept on a subagent to isolate its
context from the Coder's main session).

1. Resolve the run: `RUN` = arg or contents of `.dsstar/current_run`;
   `RD = .dsstar/runs/$RUN`.
2. Decide `MODE`:
   - `init` if `$RD/plan.md` is empty;
   - `add_step` if the last router decision was `add_step`;
   - `backtrack` if `plan.md` was just truncated.
   (When called from /ds-star, the caller tells you which.)
3. Spawn the **ds-planner** subagent with `RUN_DIR=$RD` and `MODE=<mode>`. It
   reads query/descriptions/result/`verdict.feedback` from disk and writes only
   `plan.md` (the plan SSOT).
4. Report the one-line summary it returns. Do not write `plan.md` yourself.
