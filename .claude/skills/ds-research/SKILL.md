---
name: ds-research
description: Run DS-CAST+ (DS-STAR Algorithm 2) for an open-ended research question — decompose into sub-questions, answer each with the core loop in isolated headless sub-runs, and write a cited report. Use when the user invokes /ds-research "<query>" or asks for an open-ended report/investigation over the data.
---

# /ds-research — DS-CAST+ (open-ended, Writer + sub-questions)

You are the **Researcher/Writer** (main session). You decompose the query, fan
out the core loop over sub-questions in **isolated headless sub-runs**, then write
a cited report. Budgets are hard caps — respect them.

> **Your role is orchestrator + Writer — you do NOT write analysis code.**
> The Coder lives one level down, inside each sub-run's core loop. Your job:
> decompose (via `ds-generator`), drive the sequential fan-out, write the report.
> If you find yourself writing `solution.py`-style analysis code in this session,
> you have collapsed a layer — stop and delegate to a sub-run. Because you only
> decompose + write prose, this orchestrator can run on **Sonnet** (`/model` to
> drop a tier if you launched on Opus). The code-heavy Coder tier is set
> separately, per sub-run, in Phase 2.

Let `RUN` = the research run id, `RD = .dsstar/runs/$RUN`.

## Phase 0 — Init + Analyze
1. `uv run dsstar-state init --query "<query>" --mode research` → `RUN`.
   Note the caps: `max_subq` (N_subq_max) and `max_refine_K`.
2. List `data/`; if empty, stop and ask for inputs.
3. Analyze once: spawn `ds-analyzer` per file (parallel is OK here — analyzers
   are Haiku-tier and bounded by file count, not a fan-out of full loops) → then
   `uv run dsstar-state merge-descriptions`. (These descriptions are reused by
   every sub-run, so the data is analyzed only once. For many files, batch them.)

> **Dependency rule (DS-STAR-PLAN §8/§11):** resolve ALL Python deps you might
> need with `uv add ...` **now, before fan-out**. During sub-runs, `uv add` is
> forbidden (parallel `uv add` races the lockfile). Sub-runs use `uv run` only.

## Phase 1 — Decompose
- Spawn `ds-generator` (`RUN_DIR=$RD`, `MAX_SUBQ=<max_subq>`, `MODE=init`) → it
  writes `$RD/subquestions.json` with **≤ max_subq** sub-questions.

## Phase 2 — Answer each sub-question (headless, isolated, STRICTLY SEQUENTIAL)

> **Never run sub-questions in parallel.** Every session — this orchestrator,
> each headless `claude -p`, every subagent — draws from ONE shared usage limit.
> Fanning out N headless runs at once spikes the 5-hour window and tends to kill
> *all* of them at `iter=0` (the "restart-from-zero" trap). Run
> them **one at a time, in the foreground**: each sub-question is fully promoted
> before the next starts, so finished work is banked and a quota wall costs only
> the one in flight (which is resumable).

Repeat this loop until `subq-next` reports `all_done`:

1. **Ask the cursor what's next** (fresh vs resume — derived from artifacts):
   ```
   uv run dsstar-state subq-next --run-id $RUN
   ```
   → `{"all_done": true, ...}` (go to Phase 3), or
   `{"next": {"id","subrun","action":"fresh|resume","resume_iter","question"}, ...}`.
   A sub-question is `done` only when `outputs/$subrun/answer.md` exists **and**
   its `state.iter ≥ 1` **and** `termination_reason` is set — so a quota-killed
   run (`iter=0`) is never mistaken for finished.

2. **If `action == "fresh"`** — init + seed the sub-run (idempotent: `init`
   refuses if it already exists, which is fine):
   - `uv run dsstar-state init --run-id $subrun --query "<question>" --mode core --no-current`
   - copy `$RD/descriptions/d_*.md` → `.dsstar/runs/$subrun/descriptions/`, then
     `DSSTAR_RUN_ID=$subrun uv run dsstar-state merge-descriptions`.
   **If `action == "resume"`** — do NOT re-init (that wipes progress); the
   sub-run continues from its persisted `state.iter` on relaunch.

3. **Run the core loop headless, in the FOREGROUND, ONE at a time**, pinned to
   the Coder tier:
   ```
   DSSTAR_RUN_ID=$subrun claude -p "Run the /ds-star core loop on the active run \
     (it is already initialized; the query and descriptions are in state.json). \
     Finalize with /ds-finalize." --model sonnet --permission-mode acceptEdits
   ```
   - `--model sonnet` pins the sub-run **Coder/Controller** to Sonnet (subagents
     still pick their own tiers via their frontmatter; the orchestrator is separate).
   - Foreground keeps this turn alive while it runs. Heavy runs may exceed a
     single `Bash` timeout — that's OK: the sub-run is **resumable**, so just
     loop back to step 1 and it returns as `action:"resume"` from its `iter`.

4. **Quota guard.** If the headless output contains `session limit` /
   `hit your session limit`, OR it exits without producing
   `outputs/$subrun/answer.md`:
   - `uv run dsstar-state set-termination aborted_quota --run-id $subrun`
   - **STOP the loop.** Do not launch any further sub-questions — the usage
     window is spent. Tell the user exactly where to resume (sub-question id and
     `resume_iter`); the next window picks up here automatically via `subq-next`.

5. **On success**, read `a_i` from `outputs/$subrun/answer.md` (note verified/
   unverified from `outputs/$subrun/manifest.json`), then loop back to step 1.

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
- **Fan-out is strictly sequential — never run sub-questions in parallel.** One
  foreground headless run at a time; finished work is banked, the rest resumes.
- The fan-out is driven by `dsstar-state subq-next` (fresh/resume cursor); a
  sub-question is done only with `answer.md` ∧ `iter ≥ 1` ∧ `termination_reason`.
- On a quota signal, set `aborted_quota` and STOP (resume next window). Never
  re-init a sub-run that has `iter ≥ 1` (it would wipe banked progress).
- Sub-run **Coder** runs on `--model sonnet`; this **orchestrator** writes no
  analysis code (it only decomposes + writes the report).
- No `uv add` during/after fan-out.
- Each sub-run is a full, isolated core run (own Stop-hook lifecycle via
  `DSSTAR_RUN_ID`); never share a run id between sub-questions.
