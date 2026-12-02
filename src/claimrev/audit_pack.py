"""Clean-slate cross-section audit bundle exporter (`claimrev audit-pack`).

Exports ONLY the current committed revision state — deliberately stripping revision
history, past shocks, patch rationales, and (by default) internal code/metric identifiers —
so an independent reviewer in a fresh blank context audits the work as a single coherent
system rather than anchored to the latest local patch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import NotFoundError
from .models import sha256_bytes, sha256_file, utc_now_iso
from .store import get_all_latest_claim_rows, hydrate_claim_row, resolve_task_id


def _format_scope_inline(scope: dict[str, Any]) -> str:
    if not scope:
        return "(none)"
    return json.dumps(scope, ensure_ascii=False, sort_keys=True)


def _format_invariant_operand(
    spec: Any,
    labels_by_key: dict[str, str],
    include_code_identifiers: bool,
) -> str:
    if include_code_identifiers or not isinstance(spec, str):
        return str(spec)
    if spec.startswith("metric."):
        tail = spec[len("metric.") :]
        if tail in labels_by_key:
            return f"metric[{labels_by_key[tail]}]"
        if tail.endswith(".min") or tail.endswith(".max"):
            mkey, agg = tail.rsplit(".", 1)
            if mkey in labels_by_key:
                return f"metric[{labels_by_key[mkey]}].{agg}"
        return "metric[bound]"
    return spec


def _format_invariant_line(
    inv: dict[str, Any],
    labels_by_key: dict[str, str],
    include_code_identifiers: bool,
) -> str:
    lhs = _format_invariant_operand(inv["lhs"], labels_by_key, include_code_identifiers)
    rhs_raw = inv["rhs"]
    if isinstance(rhs_raw, list):
        rhs = "[" + ", ".join(
            _format_invariant_operand(x, labels_by_key, include_code_identifiers) for x in rhs_raw
        ) + "]"
    else:
        rhs = _format_invariant_operand(rhs_raw, labels_by_key, include_code_identifiers)
    return f"`{inv['name']}` (`{lhs} {inv['op']} {rhs}`)"


def build_audit_pack(
    service: Any,
    *,
    task_id: str | None = None,
    manuscript_path: str | Path | None = None,
    include_code_identifiers: bool = False,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Build a zero-history, code-blind cross-section audit bundle for a fresh reviewer."""
    conn = service._connect()
    try:
        tid = resolve_task_id(conn, task_id)
        trow = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        assert trow is not None
        current_rev = int(trow["current_revision"])
        task_shared_params = json.loads(trow["shared_params_json"] or "{}") if "shared_params_json" in trow.keys() else {}

        latest_rows = get_all_latest_claim_rows(conn, tid)
        active_claims = [
            hydrate_claim_row(conn, r)
            for r in latest_rows
            if str(r["status"]) != "REFUTED"
        ]

        series_rows = conn.execute(
            """
            SELECT s.series_id, s.description, b.vintage_tag, a.sha256
            FROM data_series s
            LEFT JOIN data_batches b ON b.batch_id = s.current_batch_id
            LEFT JOIN artifacts a ON a.id = b.artifact_id
            WHERE s.task_id = ?
            ORDER BY s.series_id ASC
            """,
            (tid,),
        ).fetchall()

        rev_row = conn.execute(
            "SELECT revision, md_sha256, html_sha256, published_at FROM revisions WHERE task_id = ? ORDER BY revision DESC LIMIT 1",
            (tid,),
        ).fetchone()
    finally:
        conn.close()

    manuscript_text: str | None = None
    manuscript_sha256: str | None = None
    manuscript_name: str | None = None
    if manuscript_path is not None:
        mpath = Path(manuscript_path).expanduser().resolve()
        if not mpath.is_file():
            raise NotFoundError(f"Manuscript file not found: {mpath}")
        manuscript_text = mpath.read_text(encoding="utf-8")
        manuscript_sha256 = sha256_file(mpath)
        manuscript_name = mpath.name

    # Group active claims by shared parameter set for cross-section back-substitution
    param_to_claims: dict[str, list[dict[str, Any]]] = {}
    for c in active_claims:
        for pkey in c.get("shared_params", []):
            param_to_claims.setdefault(str(pkey), []).append(c)

    summary_claims = [c for c in active_claims if c.get("claim_role") == "summary"]
    detail_claims = [c for c in active_claims if c.get("claim_role") != "summary"]
    claims_by_id = {c["claim_id"]: c for c in active_claims}

    lines: list[str] = []
    lines.append(f"# Clean-Slate Cross-Section Audit Pack: {trow['title']}")
    lines.append("")
    lines.append("> **Audit Context Policy**: This bundle contains **only** the current state of claims,")
    lines.append("> rendered numerical quantities, shared state parameters, and invariants. Revision history,")
    lines.append("> prior patch notes, and previous review comments are intentionally omitted to prevent")
    lines.append("> patch tunnel vision and conversational anchoring.")
    if not include_code_identifiers:
        lines.append("> Internal metric/macro variable identifiers are also hidden (code-blind view) so every")
        lines.append("> quantity is judged strictly by its rendered label, unit, statistical meaning, and basis.")
    lines.append("")

    # Embedded domain-agnostic audit protocol
    lines.append("## Independent Audit Protocol")
    lines.append("")
    lines.append("Evaluate this bundle strictly as a **standalone, self-contained system**. Classify every verified finding into exactly one category:")
    lines.append("")
    lines.append("- **Category A (Blocking Internal Defect)**: Internal mathematical, logical, or empirical contradiction; incompatible comparison basis (e.g., noiseless vs. noisy, unconditional vs. conditional); cross-section or cross-table numerical conflict; or a summary/abstract/conclusion claim whose stated bound or wording exceeds the underlying detail sections.")
    lines.append("- **Category B (Local Polish / Errata)**: Minor wording ambiguity, caption note clarification, or presentation detail that does not affect quantitative validity.")
    lines.append("- **Category C (Out-of-Scope Extension)**: New datasets, extra model dimensions, or broader scope outside the stated scope contract. Label explicitly as Category C and **never** treat as a blocking defect.")
    lines.append("")
    lines.append("**Stopping Rule & Zero-Finding Honesty**:")
    lines.append("- If you find **zero verified Category A defects**, end with `VERDICT: READY_TO_FREEZE (0 Category A defects)`.")
    lines.append("- Reporting zero Category A defects is a valid, expected outcome. Do **not** invent speculative issues, extrapolate unverified formulas, or promote Category C extensions into Category A just to produce extra comments.")
    lines.append("")
    lines.append("**Required Four-Pass Checklist**:")
    lines.append("1. **Cross-Section Back-Substitution**: Take every shared state/parameter set below and verify it simultaneously satisfies every section and table referencing it.")
    lines.append("2. **Code-Blind Semantic & Basis Check**: For every rendered number, verify its unit, statistical meaning, comparison basis, conditioning floor/filter, and bound direction match the prose literally.")
    lines.append("3. **Summary-to-Detail Alignment**: Verify every `summary` claim (Abstract / Summary Table / Conclusions) stays within the envelope of its underlying `detail` claims (inequalities must cover all underlying settings; never rounded down).")
    lines.append("4. **Scope & Falsification Check**: Verify no claim overstates its stated scope or contradicts its own falsification criteria.")
    lines.append("")

    # Snapshot Fingerprints
    lines.append("## Current Snapshot Fingerprints")
    lines.append("")
    lines.append(f"- **Revision**: `v{current_rev}`")
    if rev_row and rev_row["md_sha256"]:
        lines.append(f"- **Published Report SHA-256**: `{rev_row['md_sha256']}`")
    if series_rows:
        for s in series_rows:
            vtag = f" (vintage `{s['vintage_tag']}`)" if s["vintage_tag"] else ""
            sha = s["sha256"] or "n/a"
            lines.append(f"- **Data Series `{s['series_id']}`**{vtag}: SHA-256 `{sha}`")
    if manuscript_name and manuscript_sha256:
        lines.append(f"- **Attached Rendered Manuscript (`{manuscript_name}`)**: SHA-256 `{manuscript_sha256}`")
    lines.append("")

    # Cross-section shared parameter index
    lines.append("## Cross-Section Shared Parameter Index")
    lines.append("")
    if param_to_claims or task_shared_params:
        all_param_keys = sorted(set(param_to_claims.keys()) | set(task_shared_params.keys()))
        for pkey in all_param_keys:
            lines.append(f"### Shared Parameter Set: `{pkey}`")
            if pkey in task_shared_params:
                lines.append(f"- **Canonical Values**: `{json.dumps(task_shared_params[pkey], ensure_ascii=False, sort_keys=True)}`")
            linked = param_to_claims.get(pkey, [])
            if linked:
                lines.append("- **Coupled Claims (back-substitute across all of these)**:")
                for c in linked:
                    loc = c["location"] or "Unspecified location"
                    lines.append(f"  - `{c['claim_id']}` ({loc}, role=`{c['claim_role']}`): {c['statement']}")
            else:
                lines.append("- **Coupled Claims**: *(none declared)*")
            lines.append("")
    else:
        lines.append("*No shared parameter sets declared on active claims.*")
        lines.append("")

    # Summary vs Detail alignment map
    if summary_claims:
        lines.append("## Summary-Surface Alignment Map (Abstract / Summary Tables / Conclusions)")
        lines.append("")
        for sc in summary_claims:
            loc = sc["location"] or "Summary"
            lines.append(f"### `{sc['claim_id']}` — {loc} (`summary`)")
            lines.append(f"- **Summary Statement**: {sc['statement']}")
            lines.append(f"- **Scope**: `{_format_scope_inline(sc['scope'])}`")
            deps = sc.get("depends_on_claims", [])
            if deps:
                lines.append("- **Underlying Detail Claims**:")
                for dep_id in deps:
                    dc = claims_by_id.get(dep_id)
                    if dc:
                        dloc = dc["location"] or "Body"
                        lines.append(f"  - `{dep_id}` ({dloc}): {dc['statement']}")
                    else:
                        lines.append(f"  - `{dep_id}` *(inactive/withdrawn)*")
            if sc.get("invariants"):
                sc_labels = {
                    str(m.get("metric_key")): str(m.get("label") or "(unlabeled)")
                    for m in sc.get("bound_metrics", [])
                    if m.get("metric_key")
                }
                lines.append("- **Declared Envelope / Consistency Invariants**:")
                for inv in sc["invariants"]:
                    lines.append(f"  - {_format_invariant_line(inv, sc_labels, include_code_identifiers)}")
            lines.append("")

    # All active claims (code-blind rendered view)
    lines.append("## Active Claims & Rendered Quantitative Evidence")
    lines.append("")
    ordered_claims = summary_claims + detail_claims
    for c in ordered_claims:
        loc = c["location"] or "Unspecified location"
        lines.append(f"### `{c['claim_id']}` — {loc} (role=`{c['claim_role']}`, status=`{c['status']}`)")
        lines.append("")
        lines.append(f"**Statement**: {c['statement']}")
        lines.append("")
        lines.append(f"- **Scope**: `{_format_scope_inline(c['scope'])}`")
        if c.get("shared_params"):
            lines.append(f"- **Shared Parameters**: `{', '.join(c['shared_params'])}`")
        if c.get("depends_on_claims"):
            lines.append(f"- **Depends On Claims**: `{', '.join(c['depends_on_claims'])}`")
        if c.get("falsification_criteria"):
            lines.append(f"- **Falsification Criteria**: {c['falsification_criteria']}")
        if c.get("invariants"):
            c_labels = {
                str(m.get("metric_key")): str(m.get("label") or "(unlabeled)")
                for m in c.get("bound_metrics", [])
                if m.get("metric_key")
            }
            inv_strs = [_format_invariant_line(inv, c_labels, include_code_identifiers) for inv in c["invariants"]]
            lines.append(f"- **Active Invariants**: {', '.join(inv_strs)}")

        bms = c.get("bound_metrics", [])
        if bms:
            lines.append("")
            if include_code_identifiers:
                lines.append("| Rendered Label | Metric Key | Value | Unit | Statistical Meaning | Basis | Comparison Group | n |")
                lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
            else:
                lines.append("| Rendered Label | Value | Unit | Statistical Meaning | Basis | Comparison Group | n |")
                lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for m in bms:
                lbl = str(m.get("label") or "(unlabeled)").replace("|", "\\|")
                val = str(m.get("display_value", m.get("value", ""))).replace("|", "\\|")
                unit = str(m.get("unit", "")).replace("|", "\\|")
                sm = str(m.get("stat_meaning", "")).replace("|", "\\|")
                basis = str(m.get("basis") or "(unspecified)").replace("|", "\\|")
                cg = str(m.get("comparison_group") or "—").replace("|", "\\|")
                n = str(m.get("sample_n", ""))
                if include_code_identifiers:
                    mkey = str(m.get("metric_key", "")).replace("|", "\\|")
                    lines.append(f"| {lbl} | `{mkey}` | `{val}` | {unit} | {sm} | {basis} | {cg} | {n} |")
                else:
                    lines.append(f"| {lbl} | `{val}` | {unit} | {sm} | {basis} | {cg} | {n} |")
        lines.append("")

    if manuscript_text is not None:
        lines.append("---")
        lines.append("")
        lines.append(f"## Attached Rendered Manuscript (`{manuscript_name}`)")
        lines.append("")
        lines.append(manuscript_text.rstrip())
        lines.append("")

    markdown = "\n".join(lines).rstrip() + "\n"
    content_sha = sha256_bytes(markdown.encode("utf-8"))

    written_path: str | None = None
    if output_path is not None:
        out_p = Path(output_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(markdown, encoding="utf-8")
        written_path = str(out_p)

    return {
        "task_id": tid,
        "revision": current_rev,
        "generated_at": utc_now_iso(),
        "code_blind": not include_code_identifiers,
        "active_claim_count": len(active_claims),
        "summary_claim_count": len(summary_claims),
        "shared_param_groups": sorted(param_to_claims.keys()),
        "content_sha256": content_sha,
        "output_path": written_path,
        "markdown": markdown,
    }
