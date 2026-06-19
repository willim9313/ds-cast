---
name: ds-star
description: Run the DS-CAST core loop (DS-STAR Algorithm 1) to answer a well-defined data-science question against files in data/. Use when the user invokes /ds-star "<query>" or asks to analyze/model/answer a concrete question over the project's data.
---

# /ds-star — DS-CAST core loop (Controller + Coder)

You are the **Controller and Coder** (Opus). You drive the plan→code→execute→
verify→route loop. The LLM (you, and the subagents) make only semantic
judgements; **all state mutation goes through the `dsstar-*` helpers** — never
hand-write `iter`, `status`, `termination_reason`, `verdict.json`, `router.json`,
or `plan.md`.

> **Boundary (DS-STAR-PLAN §3):** the Stop hook only guarantees (1) you can't end
> the turn while the loop is unfinished and (2) the loop always terminates. It
> does **not** guarantee each round runs verifier→router→truncate→replan→recode
> correctly — that is YOUR contract below. Follow it faithfully.

Let `RUN` = the run id (printed by init), `RD` = `.dsstar/runs/$RUN`.

## Phase 0 — Init
1. **If env `DSSTAR_RUN_ID` is set and that run already exists** (headless
   sub-run, e.g. from /ds-research): use it as `RUN`, read the query from its
   `state.json`, and **do not init**. Otherwise:
   `uv run dsstar-state init --query "<the user's query>" --mode core` → capture `RUN`.
2. List `data/`. If empty, tell the user to add files and stop.
3. `uv run dsstar-state set-phase analyze`.

## Phase 1 — Analyze (parallel)
- **If `state.descriptions` is already non-empty** (seeded by a parent run), skip
  this phase. Otherwise spawn **one `ds-analyzer` subagent per data file, in
  parallel** (one message, multiple Agent calls). Give each: `TARGET=<path>`,
  `RUN_DIR=$RD`, `INDEX=<n>`.
- After **all** return: `uv run dsstar-state merge-descriptions` (aggregates the
  per-file `d_*.md` — done once by you to avoid a write race).

## Phase 2 — Initial plan
1. Spawn `ds-planner` with `RUN_DIR=$RD`, `MODE=init` → it writes `plan.md` (p0).
2. **You (Coder)** write `$RD/solution.py` implementing the plan. The script must
   read inputs from `data/`, `print(...)` the results the verifier needs to
   judge, and write any artifacts (plots/processed data/models) into the dir in
   env var `DSSTAR_OUT`.
3. `uv run dsstar-run --run-id $RUN`. It writes the FULL output to `result.txt`
   and echoes only a tail. If exec failed, go to **Debug** (below) before
   proceeding.
4. `uv run dsstar-state set-phase loop`.

## Phase 3 — The loop
Repeat:
1. Spawn `ds-verifier` (`RUN_DIR=$RD`) → it writes `verdict.json` (iter-stamped).
   SubagentStop validates the schema + iter; if it blocked, the subagent rewrote.
2. Read `$RD/verdict.json`. **Only trust it if `verdict.iter == state.iter`.**
   - If `value == "sufficient"` → go to **Phase 4**.
   - Else continue.
3. Spawn `ds-router` (`RUN_DIR=$RD`) → it writes `router.json` (iter-stamped).
4. Read `router.w`:
   - `"add_step"` → `uv run dsstar-plan snapshot --run-id $RUN`, then spawn
     `ds-planner` with `MODE=add_step`.
   - integer `l` → `uv run dsstar-plan truncate $((l-1)) --run-id $RUN`
     (keeps steps `0..l-1`; this also snapshots the abandoned branch as
     superseded), then spawn `ds-planner` with `MODE=backtrack`.
5. **You (Coder)** rewrite `$RD/solution.py` for the new plan.
6. `uv run dsstar-run --run-id $RUN`.
   - On exec failure → **Debug** (below).
7. `uv run dsstar-state advance --run-id $RUN` (iter++, requires a valid verdict
   for the round just finished; resets the debug budget).
8. Let the turn try to end — the Stop hook (`loop_controller`) will block you back
   into the loop unless a release condition holds (sufficient verdict /
   finalize marker / iter≥M / oscillation / stall backstop). When released it
   records `termination_reason`; then go to **Phase 4**.

### Debug sub-procedure
When `dsstar-run` reports exec failure (non-zero) and not `BUDGET_EXHAUSTED`:
spawn `ds-debugger` (`RUN_DIR=$RD`); it edits `solution.py` and re-runs. If
`dsstar-run` prints `BUDGET_EXHAUSTED` (debug budget hit for this round), do NOT
keep debugging — spawn `ds-router` to backtrack, or if the router cannot find a
recoverable step, run `uv run dsstar-state set-termination debug_failed` and go
to Phase 4.

## Phase 4 — Finalize
Invoke the **/ds-finalize** skill. It selects the right source (verified current
solution if `termination_reason==sufficient`, else the best-effort snapshot),
atomically promotes deliverables into `outputs/$RUN/`, and writes `answer.md`
(+ `manifest.json`). Then summarize the answer to the user, noting clearly if it
is **unverified**.

## Invariants (do not violate)
- Never hand-write `iter`/`status`/`termination_reason`/`plan.md`/`verdict.json`/
  `router.json`. Helpers and subagents own those.
- The plan lives only in `plan.md`. Need plan content? Read `plan.md`.
- A verdict/router file counts only when its `iter == state.iter`.
- Keep your own context small: rely on `result.txt` (read by the verifier) and
  the `dsstar-run` tail; don't paste whole datasets into the conversation.
