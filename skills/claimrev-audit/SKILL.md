---
name: claimrev-audit
description: Use when running an independent clean-slate peer review, auditing cross-section consistency across multi-section papers or technical reports, resolving external reviewer critiques, or gating a final submission freeze — standalone or paired with `claimrev audit-pack`.
license: MIT
metadata:
  version: "0.3.0"
  homepage: "https://github.com/NianSi-AI/claimrev"
---

# Independent Cross-Section Audit & Revision Playbook

A standalone, domain-agnostic discipline for late-stage auditing and multi-section revision of research papers, quantitative reports, and technical specs. Works **on its own** on any rendered document, or **paired with `claimrev audit-pack`** for zero-history, code-blind ledger exports.

Execute these 6 rules whenever running an external blind audit or folding review feedback into a multi-section draft.

---

## 1. Clean-Slate Audit & A/B/C Triage (Stop Anchoring & Scope Creep)

- **Failure mode**: Re-auditing inside the same revision chat anchors the reviewer to "did the last 5 bullets get edited?" while missing global contradictions. Conversely, without an explicit scope boundary, late-stage reviewers inflate reasonable simplifications into brand-new projects (scope creep).
- **Rules**:
  1. **Always start a fresh, blank context** containing **only** the current rendered artifact (e.g., final PDF/HTML/Markdown, or the output of `claimrev audit-pack`). Omit revision history, prior review threads, and defensive commentary.
  2. Force every finding into one of three strict buckets:
     - **Category A (Blocking Internal Defect)**: Internal mathematical, logical, or empirical contradiction; incompatible comparison basis; cross-section or cross-table numerical drift; or a summary claim exceeding the body's evidence.
     - **Category B (Local Polish / Errata)**: Minor wording ambiguity, caption/footnote clarification, or formatting polish that does not alter quantitative validity.
     - **Category C (Out-of-Scope Extension)**: New datasets, extra model dimensions, or expanded scope outside the stated scope contract.
  3. **Stopping Rule**: Once **0 verified Category A defects** remain, **freeze the draft immediately**. Never chase Category C suggestions with late-stage patches.

## 2. Defeat Patch Tunnel Vision (Same-State Back-Substitution & Post-Patch Scan)

- **Failure mode**: Local fixes verify only the exact metric a reviewer asked about and forget to back-substitute the same state/parameters into earlier equations, tables, or sibling sections — or introduce a new symbol/term without disambiguating it from an existing one.
- **Rules**:
  1. **Same-state full-system check**: Take any baseline or newly introduced state/parameter set and verify it simultaneously satisfies **every** coupled section, formula, table, and claim in the document.
  2. **Post-patch back-scan**: Cross-section checks do not end before editing. **After** writing each local patch or introducing a new variable/concept, scan backward and forward across the entire draft for related quantities and state their exact interface and scope explicitly.

## 3. Defeat the Code/Macro Blind Spot (Code-Blind Reading & Same-Estimator Closure)

- **Failure mode**: Automated number generation (macros, scripts, templates) prevents transcription typos but creates false confidence: a metric compiles cleanly while carrying the wrong comparison basis (e.g., noiseless/intrinsic vs. noisy/observed), an unstated conditioning floor (e.g., unconditional median placed under a conditional-on-detection table note), inverted bound polarity (e.g., a lower tail of an upper-bound functional misread as a lower bound), or mismatched validation domains.
- **Rules**:
  1. **Read the rendered output with zero code memory**: Hide variable/macro names (or use `claimrev audit-pack` in default code-blind mode) and read the finished text literally. Confirm every conditioned number states its exact **unit**, **comparison basis**, **conditioning filter/floor**, **bound direction**, and **tested domain** on the page.
  2. **Same-estimator forward closure**: Any synthetic, ablation, or conditional check added in a later section must be passed back through the **exact same estimator and measurement/error pipeline** used in the primary analysis.

## 4. Defeat Summary Overclaim (Multi-Surface Sync & Bound-Envelope Monotonicity)

- **Failure mode**: A body section is carefully qualified or narrowed, while the Abstract / Executive Summary, Summary Tables, and Conclusions retain stale unconditional wording — or a summary author mentally rounds an upper bound *down* to look cleaner even though one underlying setting exceeds it.
- **Rules**:
  1. **Three-surface sweep**: After every body-level qualification or revision, search and reconcile **Abstract / Executive Summary**, **Summary Tables**, and **Discussion / Conclusions** in the same pass.
  2. **Bound-envelope monotonicity**: Any inequality (`<=`, `<`, `~`, upper/lower bound) in a summary surface must **strictly cover** every underlying baseline setting in the body — or split explicitly into separate regimes. Never round a summary bound tighter than the underlying numbers.

## 5. Bidirectional Verification & Zero-Finding Honesty (Anti-Reward-Seeking)

- **Failure mode**: Treating reviewer critiques as automatically right causes sycophantic damage; conversely, asking an AI assistant to "dig deeper for more insights along the reviewer's line" triggers reward-seeking speculation — fabricating unverified derivations or dragging Category C complications into a converging draft.
- **Rules**:
  1. **Verify both directions**: Check both external reviewer claims **and** AI-assistant follow-up ideas directly against raw data, source code, and primary definitions before editing.
  2. **Report zero honestly**: Explicitly recognize **"0 verified Category A defects found"** as a valid, high-value outcome. In late-stage convergence, cut unverified extrapolations immediately — focus on precision and subtraction, not invention.

## 6. Freeze Gate (Immutable Fingerprints & Clean Delivery Spot-Check)

- Pin SHA-256 checksums on frozen baseline data, manifests, and verified prior outputs (e.g., `claimrev audit-pack` snapshot fingerprints) to prove zero accidental drift across iterations.
- Require a clean final build (zero build errors, unresolved references, or broken tables/overflows) and visually spot-check every modified page/table (signs, units, footnotes, alignment, page breaks) before final release.

---

## Optional Pairing with `claimrev`

If the document is tracked in a `claimrev` ledger:

```bash
# Export a zero-history, code-blind cross-section audit bundle
claimrev --store ~/.claimrev/my_project audit-pack \
  --manuscript ./rendered_report.md \
  --out ./audit_pack_v3.md
```

Feed `audit_pack_v3.md` into a **brand-new blank session** of an independent reviewer model. When it returns `VERDICT: READY_TO_FREEZE (0 Category A defects)`, stop patching and freeze.
