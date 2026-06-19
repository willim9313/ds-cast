<h1 align="center">DS-CAST</h1>
<p align="center"><b>Code, Analysis &amp; Structured Task</b></p>
<p align="center"><i>An automated data science framework for end-to-end analysis, modeling, and code generation — inspired by the concepts introduced in DS-STAR.</i></p>

<p align="center"><b>English</b> · <a href="README.zh-TW.md">繁體中文</a></p>

---

DS-CAST turns a folder of heterogeneous data and a natural-language question into a
**verified, reproducible answer** — by driving a Claude Code agent through the
plan → code → execute → verify → route loop from the
[DS-STAR paper](https://arxiv.org/abs/2509.21825) (Google Cloud / KAIST), re-implemented
on Claude Code's *native* primitives: **subagents, skills, and hooks**.

It is not a wrapper around an LLM. It is a **symbiotic operating harness**: the LLM
makes only semantic judgements, while every action that mutates state — how a verdict
becomes structured state, how results are captured, how the plan is truncated, how
`iter`/`status` advance — is owned by deterministic Python scripts. That split is what
makes the loop *terminate*, *not silently ship unverified results*, and *survive a
forgetful model*.

## How it works

```
/ds-star "<your question>"
   │  (main session = Controller + Coder, Opus)
   ├─ Phase 0  Init      create run + state.json, scan data/
   ├─ Phase 1  Analyze   parallel ds-analyzer subagents → one description per file
   ├─ Phase 2  Init plan  ds-planner → plan.md ; Coder writes solution.py ; dsstar-run
   └─ Phase 3  Loop
        ├─ ds-verifier  → verdict.json  (sufficient? — LLM-as-judge, gated)
        ├─ sufficient → Phase 4
        └─ else ds-router → router.json (add a step | backtrack to step l)
                 dsstar-plan truncate → ds-planner replans → Coder recodes → dsstar-run
                 (ds-debugger on exec failure, capped by max_debug_attempts)
        ▲ a Stop hook (loop_controller) enforces the loop deterministically
   Phase 4  /ds-finalize → atomically promote outputs/<run>/answer.md
```

For **open-ended** questions, `/ds-research` (DS-STAR+) decomposes the query into
sub-questions and runs the core loop on each in an isolated headless sub-run —
**strictly one at a time**. A deterministic cursor (`dsstar-state subq-next`) tracks
progress, so finished sub-questions are banked and an interrupted one **resumes from
its `iter`** (a sub-run that never advanced is never mistaken for done). The
orchestrator only decomposes and writes the cited report; each sub-run's Coder is
pinned to **Sonnet**. The sequential design is deliberate — every session shares one
usage budget, so a parallel fan-out can exhaust it and lose all in-flight work at once.

## The DS-STAR → Claude Code mapping

| DS-STAR agent | Claude Code primitive | Model |
|---|---|---|
| Analyzer | subagent `ds-analyzer` (parallel fan-out) | Haiku |
| Planner | subagent `ds-planner` | Sonnet |
| Coder | **main session** | Opus |
| Verifier | subagent `ds-verifier` + `SubagentStop` schema gate | Sonnet |
| Router | subagent `ds-router` + `Stop` loop gate | Sonnet |
| Debugger | subagent `ds-debugger` | Sonnet |
| Generator (DS-STAR+) | subagent `ds-generator` | Sonnet |
| Finalizer / Writer | skills `/ds-finalize`, `/ds-research` | main session |

> Subagent tiers are set in each agent's frontmatter. In `/ds-research`, the
> orchestrator and every sub-run's Coder run on **Sonnet** (pinned via
> `claude -p --model sonnet`); reserve **Opus** for the heaviest direct `/ds-star`
> coding (use `/model` to choose the interactive session's tier).

## Why it's robust (design invariants)

- **The gate never trusts an LLM-written flag.** `loop_controller` derives whether to
  continue purely from deterministic artifacts; it never reads the advisory `status`.
- **Termination is guaranteed by a stall backstop**, not by `iter≥M` — counting
  *consecutive blocks since iter last advanced*, so a model that forgets to call
  `advance` still terminates.
- **Results are captured deterministically.** `dsstar-run` writes the full output to
  `result.txt`; the verifier reads the whole thing off disk while the session only sees
  a tail.
- **Non-`sufficient` termination is never disguised as success.** Finalize marks such
  answers `unverified` and promotes the best `exec-ok`, highest-score, non-superseded
  snapshot from history.
- **One source of truth per fact:** the plan lives only in `plan.md`; `iter`/`status`/
  `termination_reason` are written only by `dsstar-state`.
- **The research fan-out is sequential and resumable.** Sub-questions run one at a
  time; a `dsstar-state subq-next` cursor banks finished work and resumes an
  interrupted sub-run from its `iter`, so a usage-limit wall costs only the one in
  flight (marked `aborted_quota`) — not the whole run.

## Layout

```
CLAUDE.md            protocol overview + main-session rules (read this first)
pyproject.toml       uv deps + console_scripts (dsstar-run/plan/state/finalize)
src/dsstar/          deterministic helpers (pure stdlib)
.claude/
  settings.json      hook registration + permission allowlist
  skills/            ds-star, ds-plan, ds-finalize, ds-research
  agents/            ds-analyzer, ds-planner, ds-verifier, ds-router, ds-debugger, ds-generator
  hooks/             loop_controller.py (Stop), validate_subagent.py (SubagentStop)
.dsstar/runs/<id>/   internal state (transient, gitignored)
data/                read-only inputs
outputs/<id>/        durable deliverables (answer.md / report.md / solution.py / artifacts)
```

## Quickstart

```bash
uv sync                         # set up the isolated environment
cp your_data.csv data/          # drop inputs into data/
# then, inside Claude Code:
/ds-star "What drives churn in this dataset, and quantify it."
/ds-research "Give me a full report on the sales trends and their causes."
```

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Claude Code. After `uv sync`, the helper
CLIs are available via `uv run dsstar-run` / `uv run dsstar-plan` / `uv run dsstar-state`.
The `.claude/` directory wires the subagents, skills, and hooks automatically when you
open the project in Claude Code.

## License

Licensed under the [Apache License 2.0](LICENSE) © 2026 William Huang.

This is an independent, clean-room re-implementation inspired by the DS-STAR paper
([arXiv:2509.21825](https://arxiv.org/abs/2509.21825), CC BY 4.0); it ships no code from
the authors and is not affiliated with or endorsed by them.

---

<p align="center"><sub>Inspired by DS-STAR (arXiv:2509.21825). Built for Claude Code.</sub></p>
