# DS-CAST — protocol for the main session

DS-CAST is a Claude-Code-native re-implementation of DS-STAR (arXiv:2509.21825):
plan → code → execute → verify → route, until the result is verified.

**Core principle:** the LLM makes only *semantic* judgements (is the result
sufficient? add a step or backtrack? how to decompose?). **Every action that
mutates structured state — and every flag a hook trusts — is owned by
deterministic `dsstar-*` scripts.** The main session must never hand-write
`iter`, `status`, `termination_reason`, `plan.md`, `verdict.json`, or
`router.json`.

## Entry points (skills)
- `/ds-star "<query>"` — core loop for a well-defined question. (Controller + Coder = you, Opus.)
- `/ds-research "<query>"` — DS-CAST+ for an open-ended report (sub-questions + cited report).
- `/ds-plan` — thin launcher for the `ds-planner` subagent (used internally).
- `/ds-finalize` — select + atomically promote deliverables to `outputs/<run>/`.

## Deterministic helpers (always via `uv run`)
- `dsstar-state init|advance|set-phase|set-termination|merge-descriptions|show`
  — the **only** writer of `iter`/`status`/`termination_reason`/descriptions.
  `advance` refuses unless the current round already has a valid `verdict.json`.
- `dsstar-run` — execute `solution.py`; writes the **full** output to
  `result.txt`, echoes only a tail, tracks `debug_attempts`.
- `dsstar-plan truncate <l> | snapshot` — the only writer that truncates
  `plan.md` (the plan SSOT) and snapshots rounds into `history/`.
- `dsstar-finalize core|promote` — best-effort selection + atomic promotion.

## The Stop-hook boundary (§3 — important)
The `Stop` hook (`loop_controller.py`) guarantees exactly two things:
1. the turn won't end while the loop is unfinished (it blocks you back in);
2. the loop **always terminates** — via a *stall backstop* counting consecutive
   blocks since `iter` last advanced (so liveness never depends on you
   remembering to call `advance`).

It does **NOT** guarantee that each round runs verifier→router→truncate→replan→
recode correctly — that is a **prompt contract** you must honor (see the
`/ds-star` skill). The hook derives its decision purely from artifacts and never
reads the advisory `status`.

`SubagentStop` (`validate_subagent.py`) validates `verdict.json`/`router.json`
schema + `iter == state.iter` and blocks the subagent to rewrite if malformed.

## Loop invariants (never violate)
- The plan lives **only** in `plan.md`. Never write a plan into `state.json`.
- A `verdict.json`/`router.json` counts only when its `iter == state.iter`
  (staleness guard — files are overwritten each round).
- Termination is guaranteed by the stall backstop, not by `iter ≥ M` alone.
- The only "real progress" signal is `iter` advancing; oscillation detection and
  the backstop both key off it. `add_step` repeats are normal progress, not
  oscillation.
- A non-`sufficient` termination is **never** shipped as success: `/ds-finalize`
  marks it unverified and selects the best non-superseded, exec-ok snapshot.
- Keep your context small: rely on `result.txt` (read by the verifier off disk)
  and the `dsstar-run` tail; don't paste datasets into the chat.

## Three-zone separation
- `data/` — read-only inputs. Never modify.
- `.dsstar/runs/<run-id>/` — transient internal state (gitignored, disposable).
- `outputs/<run-id>/` — durable deliverables (promoted atomically).

## Environment
`uv`-managed. All project code runs via `uv run …`. Hooks are pure stdlib and do
not depend on the uv environment. Recommended permission allowlist lives in
`.claude/settings.permissions.example.json`.
