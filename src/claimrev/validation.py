"""Host-guard validators: metric semantics, evidence grounding, scope diffing, and fine-grained freshness."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .errors import (
    IncompatibleComparisonError,
    MetricSemanticMismatchError,
    NotFoundError,
    UngroundedDefenseError,
    UnreviewedCoupledClaimsError,
    ValidationError,
)
from .invariants import (
    normalize_claim_role,
    normalize_invariants,
    normalize_shared_params,
    validate_claim_invariants,
    validate_comparison_groups,
)
from .models import diff_scopes, normalize_scope
from .store import get_all_latest_claim_rows, get_latest_claim_row, load_artifact_json

ACTION_TO_STATUS: dict[str, str | None] = {
    "KEEP": None,  # preserves current status
    "NARROW": "NARROWED",
    "REVISE": "ACTIVE",
    "REFUTE": "REFUTED",
    "CONDITIONAL": "CONDITIONAL",
}

VALID_RELATIONS = {"SUPPORTS", "REFUTES", "DEFENDS_AGAINST", "TRIGGERED_BY"}


def validate_metric_bindings(
    conn: sqlite3.Connection,
    task_id: str,
    bindings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Verify every metric binding exists in an archived METRICS_JSON artifact and matches unit & stat_meaning."""
    resolved: list[dict[str, Any]] = []
    cache: dict[str, dict[str, Any]] = {}
    for idx, b in enumerate(bindings):
        if not isinstance(b, dict):
            raise ValidationError(f"metric_bindings[{idx}] must be an object")
        aid = b.get("artifact_id")
        mkey = b.get("metric_key")
        if not aid or not mkey:
            raise ValidationError(
                f"metric_bindings[{idx}] requires artifact_id and metric_key",
                details={"binding": b},
            )
        if aid not in cache:
            art_row, payload = load_artifact_json(conn, task_id, aid)
            if art_row["kind"] != "METRICS_JSON":
                raise ValidationError(
                    f"Metric binding artifact {aid!r} has kind {art_row['kind']!r}, expected 'METRICS_JSON'",
                    details={"artifact_id": aid, "kind": art_row["kind"]},
                )
            cache[aid] = payload
        payload = cache[aid]
        metrics_map = payload.get("metrics", {})
        if mkey not in metrics_map:
            raise ValidationError(
                f"Metric key {mkey!r} not found in artifact {aid!r}",
                details={"artifact_id": aid, "metric_key": mkey, "available_keys": sorted(metrics_map.keys())},
            )
        rec = dict(metrics_map[mkey])

        exp_meaning = b.get("expected_stat_meaning")
        if exp_meaning is not None and rec["stat_meaning"] != exp_meaning:
            raise MetricSemanticMismatchError(
                f"Metric {mkey!r} has stat_meaning={rec['stat_meaning']!r} "
                f"(value={rec['display_value']} {rec['unit']}), which does not match "
                f"expected_stat_meaning={exp_meaning!r}",
                details={
                    "artifact_id": aid,
                    "metric_key": mkey,
                    "actual_stat_meaning": rec["stat_meaning"],
                    "expected_stat_meaning": exp_meaning,
                    "display_value": rec["display_value"],
                    "unit": rec["unit"],
                },
            )

        exp_unit = b.get("expected_unit")
        if exp_unit is not None and rec["unit"] != exp_unit:
            raise MetricSemanticMismatchError(
                f"Metric {mkey!r} has unit={rec['unit']!r}, expected_unit={exp_unit!r}",
                details={
                    "artifact_id": aid,
                    "metric_key": mkey,
                    "actual_unit": rec["unit"],
                    "expected_unit": exp_unit,
                },
            )

        rec_basis = (
            str(rec["basis"]).strip()
            if rec.get("basis") is not None and str(rec["basis"]).strip()
            else None
        )
        exp_basis = b.get("expected_basis")
        if exp_basis is not None:
            exp_basis_s = str(exp_basis).strip()
            if rec_basis != exp_basis_s:
                raise IncompatibleComparisonError(
                    f"Metric {mkey!r} has basis={rec_basis!r}, expected_basis={exp_basis_s!r}",
                    details={
                        "artifact_id": aid,
                        "metric_key": mkey,
                        "actual_basis": rec_basis,
                        "expected_basis": exp_basis_s,
                        "reason": "EXPECTED_BASIS_MISMATCH",
                    },
                )

        if b.get("basis") is not None:
            bind_basis = str(b["basis"]).strip()
            if rec_basis is not None and bind_basis and bind_basis != rec_basis:
                raise IncompatibleComparisonError(
                    f"Metric {mkey!r} artifact declares basis={rec_basis!r}; binding cannot override it to {bind_basis!r}",
                    details={
                        "artifact_id": aid,
                        "metric_key": mkey,
                        "artifact_basis": rec_basis,
                        "binding_basis": bind_basis,
                        "reason": "BASIS_OVERRIDE_CONFLICT",
                    },
                )
            if bind_basis:
                rec["basis"] = bind_basis
        elif rec_basis is not None:
            rec["basis"] = rec_basis

        if b.get("comparison_group"):
            rec["comparison_group"] = str(b["comparison_group"]).strip()

        rec["artifact_id"] = aid
        if b.get("role"):
            rec["role"] = str(b["role"])
        resolved.append(rec)
    return resolved


def validate_evidence_links(
    conn: sqlite3.Connection,
    task_id: str,
    links: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    validated: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for idx, lk in enumerate(links):
        if not isinstance(lk, dict):
            raise ValidationError(f"evidence_links[{idx}] must be an object")
        aid = lk.get("artifact_id")
        rel = lk.get("relation")
        rat = str(lk.get("rationale", "")).strip()
        if not aid or not rel:
            raise ValidationError(f"evidence_links[{idx}] requires artifact_id and relation")
        if rel not in VALID_RELATIONS:
            raise ValidationError(
                f"Invalid evidence relation {rel!r}",
                details={"valid_relations": sorted(VALID_RELATIONS)},
            )
        row = conn.execute(
            "SELECT id, kind FROM artifacts WHERE id = ? AND task_id = ?",
            (aid, task_id),
        ).fetchone()
        if not row:
            raise NotFoundError(
                f"Evidence artifact {aid!r} not found in task {task_id!r}",
                details={"artifact_id": aid, "task_id": task_id},
            )
        key = (aid, rel)
        if key not in seen:
            seen.add(key)
            validated.append(
                {
                    "artifact_id": aid,
                    "kind": row["kind"],
                    "relation": rel,
                    "rationale": rat or f"Linked artifact {aid}",
                }
            )
    return validated


def collect_dependency_closure(
    conn: sqlite3.Connection,
    task_id: str,
    target_claim_ids: list[str],
) -> tuple[dict[str, int], dict[str, str]]:
    """Collect exact latest versions of target + upstream claims, and current batches of their data series."""
    claim_versions: dict[str, int] = {}
    series_ids: set[str] = set()
    queue = list(target_claim_ids)
    visited: set[str] = set()

    while queue:
        cid = queue.pop(0)
        if cid in visited:
            continue
        visited.add(cid)
        row = get_latest_claim_row(conn, task_id, cid)
        if not row:
            raise NotFoundError(
                f"Claim {cid!r} not found in task {task_id!r}",
                details={"claim_id": cid, "task_id": task_id},
            )
        claim_versions[cid] = int(row["version"])
        for sid in json.loads(row["data_series_ids_json"]):
            series_ids.add(str(sid))
        for dep_cid in json.loads(row["depends_on_claims_json"]):
            if dep_cid not in visited:
                queue.append(str(dep_cid))

    data_batches: dict[str, str] = {}
    for sid in sorted(series_ids):
        srow = conn.execute(
            "SELECT current_batch_id FROM data_series WHERE task_id = ? AND series_id = ?",
            (task_id, sid),
        ).fetchone()
        if not srow or not srow["current_batch_id"]:
            raise ValidationError(
                f"Data series {sid!r} referenced by claim has no active batch",
                details={"series_id": sid, "task_id": task_id},
            )
        data_batches[sid] = str(srow["current_batch_id"])

    return claim_versions, data_batches


def check_freshness(
    conn: sqlite3.Connection,
    task_id: str,
    read_claim_versions: dict[str, int],
    read_data_batches: dict[str, str],
) -> list[dict[str, Any]]:
    """Check whether any relevant claim version or dependent data batch changed since proposal creation.

    Unrelated claim updates (and global task_revision advances) do NOT trigger staleness.
    """
    stale_reasons: list[dict[str, Any]] = []
    for sid, expected_batch in sorted(read_data_batches.items()):
        srow = conn.execute(
            "SELECT current_batch_id FROM data_series WHERE task_id = ? AND series_id = ?",
            (task_id, sid),
        ).fetchone()
        actual_batch = str(srow["current_batch_id"]) if srow and srow["current_batch_id"] else None
        if actual_batch != expected_batch:
            stale_reasons.append(
                {
                    "kind": "DATA_BATCH_CHANGED",
                    "series_id": sid,
                    "expected_batch_id": expected_batch,
                    "current_batch_id": actual_batch,
                }
            )
    for cid, expected_ver in sorted(read_claim_versions.items()):
        crow = get_latest_claim_row(conn, task_id, cid)
        actual_ver = int(crow["version"]) if crow else None
        if actual_ver != int(expected_ver):
            stale_reasons.append(
                {
                    "kind": "CLAIM_VERSION_CHANGED",
                    "claim_id": cid,
                    "expected_version": int(expected_ver),
                    "current_version": actual_ver,
                }
            )
    return stale_reasons


def _collect_prior_claim_artifacts(
    conn: sqlite3.Connection,
    task_id: str,
    claim_id: str,
    max_version: int,
) -> set[str]:
    """Return every artifact_id already attached to prior versions of this claim."""
    prior: set[str] = set()
    rows = conn.execute(
        "SELECT bound_metrics_json FROM claims WHERE task_id = ? AND claim_id = ? AND version <= ?",
        (task_id, claim_id, max_version),
    ).fetchall()
    for row in rows:
        for bm in json.loads(row["bound_metrics_json"] or "[]"):
            if isinstance(bm, dict) and bm.get("artifact_id"):
                prior.add(str(bm["artifact_id"]))
    link_rows = conn.execute(
        "SELECT artifact_id FROM claim_links WHERE task_id = ? AND claim_id = ? AND claim_version <= ?",
        (task_id, claim_id, max_version),
    ).fetchall()
    for row in link_rows:
        prior.add(str(row["artifact_id"]))
    return prior


def _validate_defense_links(
    conn: sqlite3.Connection,
    task_id: str,
    claim_id: str,
    action: str,
    cur_version: int,
    cur_series: list[str],
    validated_links: list[dict[str, Any]],
) -> None:
    """Anti-over-defense host guard: DEFENDS_AGAINST requires fresh empirical evidence.

    Prevents an over-defensive or lazy agent from dismissing a valid critique by
    recycling pre-existing baseline artifacts or citing non-empirical shock text.
    """
    defense_links = [lk for lk in validated_links if lk["relation"] == "DEFENDS_AGAINST"]
    if not defense_links:
        return

    if action == "REFUTE":
        raise UngroundedDefenseError(
            f"Claim {claim_id!r} cannot combine action='REFUTE' with DEFENDS_AGAINST evidence links",
            details={"claim_id": claim_id, "action": action},
        )

    trow = conn.execute("SELECT current_revision FROM tasks WHERE id = ?", (task_id,)).fetchone()
    current_task_rev = int(trow["current_revision"]) if trow else 0
    prior_claim_artifacts = _collect_prior_claim_artifacts(conn, task_id, claim_id, cur_version)

    # Active batch map for this claim's dependent data series
    active_batches: dict[str, str] = {}
    for sid in cur_series:
        srow = conn.execute(
            "SELECT current_batch_id FROM data_series WHERE task_id = ? AND series_id = ?",
            (task_id, sid),
        ).fetchone()
        if srow and srow["current_batch_id"]:
            active_batches[str(sid)] = str(srow["current_batch_id"])

    for lk in defense_links:
        aid = str(lk["artifact_id"])
        kind = str(lk["kind"])
        if kind not in {"METRICS_JSON", "DIAGNOSTIC_CODE"}:
            raise UngroundedDefenseError(
                f"DEFENDS_AGAINST on claim {claim_id!r} requires empirical evidence "
                f"(METRICS_JSON or DIAGNOSTIC_CODE), got {kind!r} ({aid})",
                details={"claim_id": claim_id, "artifact_id": aid, "kind": kind},
            )

        if aid in prior_claim_artifacts:
            raise UngroundedDefenseError(
                f"DEFENDS_AGAINST on claim {claim_id!r} cannot recycle pre-existing artifact {aid!r} "
                "from a prior claim version; run a fresh run_computation or run_diagnostic test against "
                "the critique first, or revise/narrow the claim if the critique has merit.",
                details={"claim_id": claim_id, "artifact_id": aid, "reason": "RECYCLED_PRIOR_ARTIFACT"},
            )

        # Reject artifacts produced during an earlier committed revision before the current shock cycle
        ev_rows = conn.execute(
            """
            SELECT task_revision, payload_json
            FROM events
            WHERE task_id = ? AND event_type IN ('COMPUTATION_EXECUTED', 'DIAGNOSTIC_EXECUTED')
            """,
            (task_id,),
        ).fetchall()
        for ev in ev_rows:
            payload = json.loads(ev["payload_json"] or "{}")
            ev_aids = {
                str(payload.get("artifact_id", "")),
                str(payload.get("metrics_artifact_id", "")),
                str(payload.get("code_artifact_id", "")),
            }
            if aid in ev_aids and int(ev["task_revision"]) < current_task_rev:
                raise UngroundedDefenseError(
                    f"DEFENDS_AGAINST on claim {claim_id!r} cannot cite artifact {aid!r} computed at "
                    f"earlier revision {ev['task_revision']} (current revision is {current_task_rev}); "
                    "run a fresh verification against the current critique or revise the claim.",
                    details={
                        "claim_id": claim_id,
                        "artifact_id": aid,
                        "artifact_task_revision": int(ev["task_revision"]),
                        "current_task_revision": current_task_rev,
                        "reason": "PRE_REVISION_ARTIFACT",
                    },
                )

        # If the defending artifact references one of the claim's dependent data series, it must use the latest batch
        arow = conn.execute(
            "SELECT metadata_json FROM artifacts WHERE id = ? AND task_id = ?",
            (aid, task_id),
        ).fetchone()
        if arow:
            meta = json.loads(arow["metadata_json"] or "{}")
            art_sid = str(meta.get("series_id", ""))
            art_bid = str(meta.get("batch_id", ""))
            if art_sid and art_sid in active_batches and art_bid and art_bid != active_batches[art_sid]:
                raise UngroundedDefenseError(
                    f"DEFENDS_AGAINST on claim {claim_id!r} cites artifact {aid!r} computed on stale batch "
                    f"{art_bid!r} (active batch for {art_sid!r} is {active_batches[art_sid]!r}).",
                    details={
                        "claim_id": claim_id,
                        "artifact_id": aid,
                        "series_id": art_sid,
                        "artifact_batch_id": art_bid,
                        "active_batch_id": active_batches[art_sid],
                        "reason": "STALE_DEFENSE_BATCH",
                    },
                )


def _find_transitive_dependents(
    all_rows: list[sqlite3.Row],
    source_cid: str,
) -> list[sqlite3.Row]:
    """Return active non-REFUTED claim rows that depend (directly or transitively) on source_cid."""
    children_map: dict[str, list[sqlite3.Row]] = {}
    for row in all_rows:
        if str(row["status"]) == "REFUTED":
            continue
        for dep in json.loads(row["depends_on_claims_json"] or "[]"):
            children_map.setdefault(str(dep), []).append(row)

    result: list[sqlite3.Row] = []
    seen: set[str] = {source_cid}
    queue = [source_cid]
    while queue:
        cur = queue.pop(0)
        for child in children_map.get(cur, []):
            cid = str(child["claim_id"])
            if cid not in seen:
                seen.add(cid)
                result.append(child)
                queue.append(cid)
    return result


def _validate_cross_section_coupling(
    conn: sqlite3.Connection,
    task_id: str,
    validated_changes: list[dict[str, Any]],
    seen_cids: set[str],
    policy: dict[str, Any] | None = None,
) -> None:
    """Block proposals that mutate a claim without reviewing coupled sibling/summary claims."""
    pol = policy or {}
    enforce_downstream = bool(pol.get("enforce_downstream_review", False))
    mutating = [
        ch
        for ch in validated_changes
        if (str(ch["action"]).upper() != "KEEP")
        or (str(ch["statement"]).strip() != str(ch["previous_statement"]).strip())
        or bool(ch.get("scope_diff"))
    ]
    if not mutating:
        return

    all_latest = get_all_latest_claim_rows(conn, task_id)
    active_rows = [r for r in all_latest if str(r["status"]) != "REFUTED"]

    triggers: list[dict[str, Any]] = []
    missing_by_cid: dict[str, dict[str, Any]] = {}

    for ch in mutating:
        src_cid = str(ch["claim_id"])
        src_params = set(ch.get("shared_params", []))

        # 1. Shared-parameter cross-section siblings
        if src_params:
            for row in active_rows:
                other_cid = str(row["claim_id"])
                if other_cid == src_cid or other_cid in seen_cids:
                    continue
                other_params = set(
                    json.loads(row["shared_params_json"] or "[]")
                    if "shared_params_json" in row.keys()
                    else []
                )
                overlap = sorted(src_params & other_params)
                if overlap:
                    triggers.append(
                        {
                            "kind": "SHARED_PARAM",
                            "source_claim_id": src_cid,
                            "target_claim_id": other_cid,
                            "target_location": str(row["location"] or ""),
                            "shared_params": overlap,
                        }
                    )
                    missing_by_cid.setdefault(
                        other_cid,
                        {
                            "claim_id": other_cid,
                            "location": str(row["location"] or ""),
                            "claim_role": str(row["claim_role"] if "claim_role" in row.keys() else "detail"),
                            "reasons": [],
                        },
                    )["reasons"].append(f"shared_params={overlap} with {src_cid}")

        # 2. Downstream summary-layer roll-ups (Abstract / Summary Table / Conclusions)
        #    and optional strict downstream dependencies
        for dep_row in _find_transitive_dependents(active_rows, src_cid):
            dep_cid = str(dep_row["claim_id"])
            if dep_cid in seen_cids:
                continue
            dep_role = str(dep_row["claim_role"] if "claim_role" in dep_row.keys() else "detail")
            if dep_role == "summary":
                triggers.append(
                    {
                        "kind": "SUMMARY_ROLLUP",
                        "source_claim_id": src_cid,
                        "target_claim_id": dep_cid,
                        "target_location": str(dep_row["location"] or ""),
                    }
                )
                missing_by_cid.setdefault(
                    dep_cid,
                    {
                        "claim_id": dep_cid,
                        "location": str(dep_row["location"] or ""),
                        "claim_role": dep_role,
                        "reasons": [],
                    },
                )["reasons"].append(f"summary claim depends on modified {src_cid}")
            elif enforce_downstream:
                triggers.append(
                    {
                        "kind": "DOWNSTREAM_DEPENDENCY",
                        "source_claim_id": src_cid,
                        "target_claim_id": dep_cid,
                        "target_location": str(dep_row["location"] or ""),
                    }
                )
                missing_by_cid.setdefault(
                    dep_cid,
                    {
                        "claim_id": dep_cid,
                        "location": str(dep_row["location"] or ""),
                        "claim_role": dep_role,
                        "reasons": [],
                    },
                )["reasons"].append(f"downstream claim depends on modified {src_cid}")

    if missing_by_cid:
        unreviewed_list = [missing_by_cid[cid] for cid in sorted(missing_by_cid.keys())]
        summary_parts = [
            f"{item['claim_id']}" + (f" ({item['location']})" if item["location"] else "")
            for item in unreviewed_list
        ]
        raise UnreviewedCoupledClaimsError(
            f"Modified claim(s) have unreviewed coupled claims across sections or summary surfaces: "
            f"{', '.join(summary_parts)}. Include every coupled claim explicitly in `changes` "
            "(either update it to stay consistent, or confirm it with action='KEEP' and a verification rationale).",
            details={
                "unreviewed_claims": unreviewed_list,
                "triggers": triggers,
            },
        )


def validate_change_list(
    conn: sqlite3.Connection,
    task_id: str,
    changes: list[dict[str, Any]],
    *,
    policy: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    if not isinstance(changes, list) or not changes:
        raise ValidationError("changes must be a non-empty list")

    validated_changes: list[dict[str, Any]] = []
    all_scope_diffs: dict[str, dict[str, Any]] = {}
    seen_cids: set[str] = set()

    for idx, ch in enumerate(changes):
        if not isinstance(ch, dict):
            raise ValidationError(f"changes[{idx}] must be an object")
        cid = str(ch.get("claim_id", "")).strip()
        if not cid:
            raise ValidationError(f"changes[{idx}] missing claim_id")
        if cid in seen_cids:
            raise ValidationError(f"Duplicate claim_id {cid!r} in changes")
        seen_cids.add(cid)

        action = str(ch.get("action", "")).strip().upper()
        if action not in ACTION_TO_STATUS:
            raise ValidationError(
                f"Invalid action {action!r} for claim {cid!r}",
                details={"valid_actions": sorted(ACTION_TO_STATUS.keys())},
            )

        cur_row = get_latest_claim_row(conn, task_id, cid)
        if not cur_row:
            raise NotFoundError(f"Claim {cid!r} not found in task {task_id!r}")

        cur_scope = json.loads(cur_row["scope_json"])
        cur_location = str(cur_row["location"] or "")
        cur_stmt = str(cur_row["statement"])
        cur_status = str(cur_row["status"])
        cur_series = json.loads(cur_row["data_series_ids_json"])
        cur_deps = json.loads(cur_row["depends_on_claims_json"])
        cur_metrics = json.loads(cur_row["bound_metrics_json"])
        row_keys = set(cur_row.keys())
        cur_role = normalize_claim_role(cur_row["claim_role"] if "claim_role" in row_keys else "detail")
        cur_shared_params = normalize_shared_params(
            json.loads(cur_row["shared_params_json"] or "[]") if "shared_params_json" in row_keys else []
        )
        cur_invariants = normalize_invariants(
            json.loads(cur_row["invariants_json"] or "[]") if "invariants_json" in row_keys else []
        )

        new_location = str(ch.get("location", "")).strip() or cur_location
        new_stmt = str(ch.get("statement", "")).strip() or cur_stmt
        rationale = str(ch.get("rationale", "")).strip()
        if not rationale:
            raise ValidationError(f"Claim {cid!r} change requires a non-empty rationale")

        if action == "REFUTE" and not str(ch.get("reopen_conditions", "")).strip():
            raise ValidationError(
                f"REFUTE action on {cid!r} requires non-empty reopen_conditions"
            )

        new_status = cur_status if ACTION_TO_STATUS[action] is None else str(ACTION_TO_STATUS[action])
        new_scope = normalize_scope(ch["scope"]) if "scope" in ch and ch["scope"] is not None else cur_scope
        sdiff = diff_scopes(cur_scope, new_scope)
        if sdiff:
            all_scope_diffs[cid] = sdiff

        raw_bindings = ch.get("metric_bindings")
        if raw_bindings is not None:
            resolved_metrics = validate_metric_bindings(conn, task_id, raw_bindings)
        else:
            resolved_metrics = cur_metrics

        validate_comparison_groups(cid, resolved_metrics)
        validate_claim_invariants(cid, cur_invariants, resolved_metrics, new_scope)

        validated_links = validate_evidence_links(conn, task_id, ch.get("evidence_links", []))
        _validate_defense_links(
            conn,
            task_id,
            cid,
            action,
            int(cur_row["version"]),
            cur_series,
            validated_links,
        )

        has_metrics_artifact = bool(resolved_metrics) or any(
            lk["kind"] == "METRICS_JSON" for lk in validated_links
        )
        if not has_metrics_artifact:
            raise ValidationError(
                f"Claim {cid!r} change must cite at least one verified METRICS_JSON artifact",
                details={"claim_id": cid},
            )

        linked_aids = {lk["artifact_id"] for lk in validated_links}
        for bm in resolved_metrics:
            if bm["artifact_id"] not in linked_aids:
                validated_links.append(
                    {
                        "artifact_id": bm["artifact_id"],
                        "kind": "METRICS_JSON",
                        "relation": "SUPPORTS",
                        "rationale": f"Bound metric {bm['metric_key']} ({bm['display_value']} {bm['unit']})",
                    }
                )
                linked_aids.add(bm["artifact_id"])

        validated_changes.append(
            {
                "claim_id": cid,
                "previous_version": int(cur_row["version"]),
                "previous_statement": cur_stmt,
                "action": action,
                "status": new_status,
                "location": new_location,
                "statement": new_stmt,
                "rationale": rationale,
                "scope": new_scope,
                "scope_diff": sdiff,
                "bound_metrics": resolved_metrics,
                "evidence_links": validated_links,
                "data_series_ids": cur_series,
                "depends_on_claims": cur_deps,
                "claim_role": cur_role,
                "shared_params": cur_shared_params,
                "invariants": cur_invariants,
                "reopen_conditions": ch.get("reopen_conditions"),
                "falsification_criteria": (
                    str(ch["falsification_criteria"]).strip()
                    if ch.get("falsification_criteria") is not None
                    else (cur_row["falsification_criteria"] if "falsification_criteria" in cur_row.keys() else None)
                ),
            }
        )

    _validate_cross_section_coupling(conn, task_id, validated_changes, seen_cids, policy=policy)
    return validated_changes, all_scope_diffs
