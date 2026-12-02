# Changelog

All notable changes to `claimrev` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-02

### Added
- **Cross-Section Consistency Harness (`src/claimrev/invariants.py`, `src/claimrev/audit_pack.py`)**:
  - **Cross-section & summary-layer review gate (`ERR_UNREVIEWED_COUPLED_CLAIMS`)**: Declaring `shared_params` on coupled claims across sections/tables or marking roll-up claims as `claim_role: "summary"` (Abstract / Summary Tables / Conclusions) forces any mutating edit to explicitly review all coupled sibling and transitive summary claims in the same proposal. Optional `policy.enforce_downstream_review` extends this to all downstream `depends_on_claims`.
  - **Comparison-basis & unit compatibility guard (`ERR_INCOMPATIBLE_COMPARISON`)**: Metrics bound into the same `comparison_group` must share an identical `unit` and `basis` (e.g. preventing noiseless/intrinsic model predictions from being compared against measurement-noisy observed statistics, or overriding artifact-declared bases).
  - **Declarative metric, scope & bound-envelope invariants (`ERR_INVARIANT_VIOLATION`)**: Pure JSON, zero-`eval()` assertions (`gte`, `gt`, `lte`, `lt`, `eq`, `ne`, `between`, `in_set`) over `metric.<key>`, `max_bound_metric`, `min_bound_metric`, and `scope.<path>` — enforced fail-closed at both Revision-1 import and every subsequent revision (immutable by agents during `propose_revision`).
  - **Zero-history, code-blind cross-section audit pack (`claimrev audit-pack`)**: Exports ONLY the current committed revision state — stripping revision history, past shocks, patch rationales, and (by default) internal `metric_key` identifiers — with a shared-parameter index, summary-to-detail alignment map, optional `--manuscript` attachment with SHA-256 fingerprints, and an embedded A/B/C triage, stopping rule (`READY_TO_FREEZE`), and zero-finding honesty protocol.
  - **Standalone universal audit companion skill (`skills/claimrev-audit/SKILL.md`)**: Domain-agnostic 6-rule playbook for independent blind peer review and multi-section revision, kept cleanly separate from the restrained core [`skills/claimrev/SKILL.md`](skills/claimrev/SKILL.md).
- **Zero-plugin declarative onboarding (`claimrev init --spec manifest.json`)**: Bootstrap any CSV/JSON/TSV research paper or recurring analytics report without writing a custom Python plugin (`src/claimrev/init_manifest.py`, `inline_metrics`, `baseline_diagnostics`, `falsification_criteria`, `shared_params`, `claim_role`, `invariants`).
- **Two ready-to-use zero-plugin templates**:
  - `templates/paper_rebuttal/`: Post-draft paper rebuttal & ablation baton-pass template (after 0→1 drafting in ARIS / ARS-Codex / Codex).
  - `templates/kpi_weekly_report/`: Recurring weekly analytics living-report template.
- **Explicit object-level permission policies (`src/claimrev/policy.py`, `claimrev policy`)**:
  - `frozen_claims` and `allowed_target_claims` lock down exact agent target boundaries (`ERR_OBJECT_BOUNDARY_VIOLATION`).
  - `mutable_scope_keys` allows benign metadata keys (e.g. `reporting.as_of_week`, `notes.*`) to update autonomously with zero human clicks while keeping all analytical cutoffs fail-closed protected.
- **Ed25519 cryptographic human approval seals (`src/claimrev/signing.py`, `claimrev seal-init`)**:
  - Asymmetric Ed25519 signatures over `(task_id, decision_id, proposal_id, snapshot_sha256, selected_option, resolved_by)` verified at `commit_revision` against a host-pinned public key (`CLAIMREV_APPROVAL_PUBKEY_PATH`), defeating direct same-UID SQLite tampering and forged keys (`ERR_INVALID_APPROVAL_SIGNATURE`).
- **Zero-mouse resident approval daemon (`src/claimrev/gate.py`, `claimrev gate`) + agent auto-resume**:
  - Watches for `PENDING` decisions, sends native desktop notifications, resolves & signs with 1 keystroke (`1`/`2`/...) without browser clicks, and pairs with read-only `get_task_state(wait_for_decision_id=..., wait_timeout_sec=...)` so waiting agents auto-resume seamlessly.
- **OS-level diagnostic sandbox (`src/claimrev/diagnostics.py`)**:
  - macOS `sandbox-exec` Seatbelt profile denies all network egress, blocks all writes outside the ephemeral temp directory, blocks reading sensitive credential folders (`~/.ssh`, `~/.aws`, `~/.dsh`, `~/.claude`, `~/.codex`, `~/.claimrev-keys`) and the claimrev ledger `store_dir`, stages read-only (`0444`) data copies, strips host API-key env vars, and enforces POSIX `RLIMIT_FSIZE`.
- **Anti-over-defense host guard (`ERR_UNGROUNDED_DEFENSE`) & epistemic symmetry**:
  - Rejects `DEFENDS_AGAINST` links recycling pre-existing baseline/prior-revision artifacts, stale data batches, non-empirical artifacts, or contradictory `REFUTE` actions; updates MCP instructions symmetrically for anti-sycophancy, anti-over-defense, mixed critiques, and single-gate discipline for mixed data + scope requests.
- **Epistemic Symmetry & Boundary eval suite (`eval/symmetry_scenarios.py`, `--suite symmetry`)**:
  - 3 new mirror pairs (6 instances) testing anti-over-defense on valid subtle critiques, mixed partial critiques, frozen object boundaries, and zero-click autonomous scope metadata.
- **Multi-harness support & CI**: Open `agentskills.io` [`skills/claimrev/SKILL.md`](skills/claimrev/SKILL.md), [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md) (Claude Code, Codex CLI, Cursor, DeepSeek Harness, `uvx`), GitHub Actions CI, `CONTRIBUTING.md`, and complete PyPI wheel packaging (`package-data` verified).

## [0.2.0] - 2026-11-26

### Added
- Domain-agnostic SQLite WAL claim revision ledger, immutable content-addressed artifact archive, and official stdio MCP server exposing 7 agent-side tools (no human approval tool on MCP).
- Canonical scope-diff human gate (`UNAPPROVED_SCOPE_SHIFT`), typed `METRICS_JSON` statistical semantics guard (`ERR_METRIC_SEMANTIC_MISMATCH`), and fine-grained data-batch freshness invalidation (`ERR_STALE_DATA_BATCH`).
- Isolated `run_diagnostic` Python sandbox for agent-authored verification scripts and first-class `DEFENDS_AGAINST` rendering.
- Local `127.0.0.1` one-time-token Human Decision Surface (`claimrev approve-web`) with idempotency, conflict 409, and deterministic crash recovery (`claimrev recover`).
- Cross-domain examples: JWST Little Red Dots (`lrd_width`) and Federal Reserve ALFRED payroll revisions (`alfred_payems`).
- 43-trajectory contamination-audited evaluation harness (`eval/`) and report (`docs/EVALUATION_REPORT.md`).
