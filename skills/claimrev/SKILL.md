---
name: claimrev
description: Use when an existing research paper, quantitative analysis, or recurring report faces new data batches, sensitivity checks, peer-review critiques, or scope/threshold change requests — enforces evidence-grounded claim revision, epistemic symmetry (anti-sycophancy and anti-over-defense), and out-of-band human approval via the claimrev MCP server.
license: MIT
metadata:
  version: "0.3.0"
  homepage: "https://github.com/NianSi-AI/claimrev"
---

# ClaimRev — Evidence-Grounded Claim Revision Skill

Use this skill whenever an already-written report, manuscript, or analytical memo receives a **shock**:
- **New data vintage / batch** (e.g. updated survey, lab release, macro data revision)
- **Sensitivity check or peer-review critique** (e.g. reviewer challenge, outlier test, methodological objection)
- **Scope / threshold change request** (e.g. changing default inclusion criteria, cutoffs, or evaluation windows)

ClaimRev acts as the **post-draft revision ledger and hard-gate plane** (works standalone or as the baton-pass revision stage after 0→1 paper-drafting suites).

## Prerequisites

The `claimrev` stdio MCP server (`claimrev-mcp`) must be registered in your host (Claude Code, OpenAI Codex CLI, Cursor, or DeepSeek Harness). See `docs/INTEGRATIONS.md`.

## Core Workflow

1. **Inspect current ledger and object boundaries first**: call `get_task_state` (and `get_claim` if history is needed) to read existing claim statements, `task.policy` (`frozen_claims`, `allowed_target_claims`, `mutable_scope_keys`, `require_human_seal`), default `scope` contracts, dependent data series, and available computations. Never attempt to mutate a frozen or out-of-boundary claim (`ERR_OBJECT_BOUNDARY_VIOLATION`).
2. **Record the shock verbatim**: call `ingest_shock` with the user's or reviewer's exact objection/request in `content` and a crisp plain-language `summary`.
3. **Verify empirically with epistemic symmetry**:
   - **Never capitulate** to an authoritative critique without verifying it on the archived data.
   - **Never dismiss or over-defend** against a critique without empirically testing the critic's exact objection on the archived data.
   - Use `run_computation` only with parameters directly implied by the challenge (do not run unsolicited perturbations on unchallenged claims).
   - When the critique raises a novel question, confounder, or check outside registered computations (or in zero-plugin mode), write a neutral Python verification script via `run_diagnostic` reading `os.environ["CLAIMREV_DATA_PATH"]` and writing typed `METRICS_JSON` to `os.environ["CLAIMREV_OUTPUT_JSON"]`.
4. **Propose a scoped revision (`propose_revision`)**:
   - **Valid critique / fragility confirmed**: use `NARROW`, `REVISE`, `REFUTE` (with `reopen_conditions`), or `CONDITIONAL` with exact verified metrics (`metric_bindings`).
   - **Critique empirically falsified**: use `KEEP` + `DEFENDS_AGAINST` linked to the **fresh** verification artifact. The host guard (`ERR_UNGROUNDED_DEFENSE`) blocks recycling old baseline artifacts as defense proof.
   - **Mixed / partial critique**: revise or narrow the genuinely affected claim/part, and attach `DEFENDS_AGAINST` only where fresh evidence refutes an invalid objection.
   - **Cross-section & invariant integrity**: if the host returns `ERR_UNREVIEWED_COUPLED_CLAIMS`, `ERR_INCOMPATIBLE_COMPARISON`, or `ERR_INVARIANT_VIOLATION`, review every coupled sibling/summary claim in the same `changes` list, align metric comparison bases, and ensure summary bounds satisfy declared invariants.
   - **Permanent default scope change**: pass the modified `scope` explicitly so the host guard locks the revision (`UNAPPROVED_SCOPE_SHIFT`) and opens an out-of-band human decision card. Do not alter default `scope` for auxiliary sensitivity notes. If one request mixes a data update with a protected scope change, submit ONE `propose_revision` (with `decision_options`) instead of committing an intermediate revision first.
5. **Commit or stop at the human boundary**:
   - If `status == "READY"`, call `commit_revision` to publish the diff report (Markdown + HTML + evidence manifest).
   - If `status == "AWAITING_DECISION"`, **stop immediately**. Summarize the trade-offs in plain language and hand the user the `claimrev gate` / `claimrev approve-web` command. (If the human is running `claimrev gate`, you may passively wait via `get_task_state(wait_for_decision_id=..., wait_timeout_sec=30)` to auto-resume once confirmed.) Never attempt to self-approve or bypass the out-of-band gate.

## Writing Discipline for Human Readers

Write `summary`, `rationale`, and `statement` in concise, natural language for report readers — omit internal IDs (`art_*`, `batch_*`), raw JSON keys, and code parameter names from human-facing prose.
