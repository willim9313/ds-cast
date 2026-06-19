---
name: ds-research
description: Run DS-CAST+ (DS-STAR Algorithm 2) for an open-ended research question — decompose into sub-questions, answer each with the core loop in isolated headless sub-runs, and write a cited report. Use when the user invokes /ds-research "<query>" or asks for an open-ended report/investigation over the data.
---

# /ds-research — DS-CAST+ (open-ended, Writer + sub-questions)

You are the **Researcher/Writer** (main session). You decompose the query, fan
out the core loop over sub-questions in **isolated headless sub-runs**, then write
a cited report. Budgets are hard caps — respect them.

Let `RUN` = the research run id, `RD = .dsstar/runs/$RUN`.

## Phase 0 — Init + Analyze
1. `uv run dsstar-state init --query "<query>" --mode research` → `RUN`.
   Note the caps: `max_subq` (N_subq_max) and `max_refine_K`.
2. List `data/`; if empty, stop and ask for inputs.
3. Analyze once: spawn `ds-analyzer` per file (parallel) → then
   `uv run dsstar-state merge-descriptions`. (These descriptions are reused by
   every sub-run, so the data is analyzed only once.)

> **Dependency rule (DS-STAR-PLAN §8/§11):** resolve ALL Python deps you might
> need with `uv add ...` **now, before fan-out**. During sub-runs, `uv add` is
> forbidden (parallel `uv add` races the lockfile). Sub-runs use `uv run` only.

## Phase 1 — Decompose
- Spawn `ds-generator` (`RUN_DIR=$RD`, `MAX_SUBQ=<max_subq>`, `MODE=init`) → it
  writes `$RD/subquestions.json` with **≤ max_subq** sub-questions.

## Phase 2 — Answer each sub-question (headless, isolated)
For each sub-question `f_i` (id `fN`):
1. `subrun="$RUN-$id"`; init it without touching current_run:
   `uv run dsstar-state init --run-id $subrun --query "<f_i text>" --mode core --no-current`
2. Seed the shared analysis into the sub-run so it skips re-analysis:
   copy `$RD/descriptions/d_*.md` into `.dsstar/runs/$subrun/descriptions/`, then
   `DSSTAR_RUN_ID=$subrun uv run dsstar-state merge-descriptions`.
3. Run the core loop headless with its own run id:
   ```
   DSSTAR_RUN_ID=$subrun claude -p "Run the /ds-star core loop on the active run \
     (it is already initialized; the query and descriptions are in state.json). \
     Finalize with /ds-finalize." --permission-mode acceptEdits
   ```
   (You may run sub-questions sequentially, or a few in parallel as background
   Bash tasks — each carries its own `DSSTAR_RUN_ID`, so they don't collide.)
4. Collect the answer `a_i` from `outputs/$subrun/answer.md` (note its
   verified/unverified status from `outputs/$subrun/manifest.json`).

## Phase 3 — Write the report (Writer, eq. 12)
Write `$RD/report_draft.md`: a coherent report answering the original query,
**citing each sub-question** inline, e.g. `[f1]`, with a "Sub-questions" section
listing each `f_i`, its answer summary, and whether it was verified. Be explicit
about any unverified sub-answers.

## Phase 4 — Refine (≤ max_refine_K rounds)
Up to `max_refine_K` times, if the report has gaps:
1. Spawn `ds-generator` (`MODE=refine`) → it may add follow-up sub-questions
   (still ≤ max_subq total). 2. Answer the *new* ones via Phase 2. 3. Rewrite
   `report_draft.md`. Stop early when the report is complete.

## Phase 5 — Promote
1. `uv run dsstar-finalize promote --run-id $RUN --src $RD/report_draft.md --dest-name report.md`
2. Copy the sub-question evidence for discoverability:
   place each `outputs/$subrun/answer.md` under `outputs/$RUN/subquestions/`.
3. Report to the user: the report location (`outputs/$RUN/report.md`) and a short
   summary, flagging any unverified sub-answers.

## Invariants
- Never exceed `max_subq` total sub-questions or `max_refine_K` refine rounds.
- No `uv add` during/after fan-out.
- Each sub-run is a full, isolated core run (own Stop-hook lifecycle via
  `DSSTAR_RUN_ID`); never share a run id between sub-questions.
