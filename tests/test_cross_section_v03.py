"""Tests for claimrev v0.3.0 Cross-Section Consistency Harness primitives:
1. Cross-section shared-parameter & summary-layer review gate (`ERR_UNREVIEWED_COUPLED_CLAIMS`).
2. Comparison-basis & unit compatibility guard (`ERR_INCOMPATIBLE_COMPARISON`).
3. Declarative metric / scope / bound-envelope invariants (`ERR_INVARIANT_VIOLATION`).
4. Zero-history, code-blind cross-section audit bundle (`claimrev audit-pack`).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from claimrev.cli import main as cli_main
from claimrev.errors import (
    IncompatibleComparisonError,
    InvariantViolationError,
    UnreviewedCoupledClaimsError,
)
from claimrev.init_manifest import init_store_from_manifest
from claimrev.service import ClaimRevService


def _write_dummy_csv(tmp_path: Path, name: str = "data.csv") -> Path:
    p = tmp_path / name
    p.write_text("id,val\n1,0.05\n", encoding="utf-8")
    return p


def _metric(
    key: str,
    label: str,
    value: float | list[float],
    *,
    unit: str = "dex",
    stat_meaning: str = "point_estimate",
    basis: str | None = None,
    sample_n: int = 30,
) -> dict:
    rec = {
        "metric_key": key,
        "label": label,
        "value": value,
        "display_value": str(value),
        "unit": unit,
        "stat_meaning": stat_meaning,
        "sample_n": sample_n,
    }
    if basis is not None:
        rec["basis"] = basis
    return rec


# ---------------------------------------------------------------------------
# 1. Cross-Section Shared-Parameter & Summary-Layer Review Gate
# ---------------------------------------------------------------------------


def test_shared_params_coupling_blocks_local_patch_and_passes_when_siblings_reviewed(tmp_path: Path) -> None:
    csv_path = _write_dummy_csv(tmp_path)
    svc = ClaimRevService(tmp_path / "store")
    svc.create_task(
        task_id="cross_sec_demo",
        title="Cross-section shared state demo",
        shared_params={"shared_state_alpha": {"temp": 10000, "density": 3e11}},
    )
    svc.ingest_data_batch(task_id="cross_sec_demo", series_id="obs", file_path=csv_path)
    m_base = svc.import_baseline_metrics(
        task_id="cross_sec_demo",
        title="Baseline metrics",
        series_id="obs",
        metrics={
            "optical_depth_line": _metric("optical_depth_line", "Line-center optical depth", 0.2, unit="dimless"),
            "continuum_budget": _metric("continuum_budget", "Continuum emission budget", 1.0, unit="norm"),
            "table3_pass_flag": _metric("table3_pass_flag", "Table 3 regime pass score", 1.0, unit="flag"),
        },
    )
    aid = m_base["artifact_id"]

    svc.import_initial_claims(
        task_id="cross_sec_demo",
        summary="Initial three-section claims sharing a baseline state",
        claims=[
            {
                "claim_id": "S41",
                "location": "Section 4.1",
                "statement": "Under the baseline state, line-center optical depth remains optically thin (0.2).",
                "data_series_ids": ["obs"],
                "shared_params": ["shared_state_alpha"],
                "scope": {"regime": "baseline"},
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "optical_depth_line",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "dimless",
                    }
                ],
            },
            {
                "claim_id": "S42",
                "location": "Section 4.2",
                "statement": "Under the baseline state, the continuum budget matches observations (1.0).",
                "data_series_ids": ["obs"],
                "shared_params": ["shared_state_alpha"],
                "scope": {"regime": "baseline"},
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "continuum_budget",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "norm",
                    }
                ],
            },
            {
                "claim_id": "T3",
                "location": "Table 3",
                "statement": "Summary table marks the baseline state as passing all optical-depth checks.",
                "data_series_ids": ["obs"],
                "shared_params": ["shared_state_alpha"],
                "scope": {"regime": "baseline"},
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "table3_pass_flag",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "flag",
                    }
                ],
            },
        ],
    )

    # Patch tunnel vision: editing S42 alone MUST fail because S41 and T3 share `shared_state_alpha`!
    with pytest.raises(UnreviewedCoupledClaimsError) as exc:
        svc.propose_revision(
            task_id="cross_sec_demo",
            summary="Patch Section 4.2 continuum calculation only",
            changes=[
                {
                    "claim_id": "S42",
                    "action": "REVISE",
                    "statement": "Under the denser revised state, the continuum budget matches observations (1.0).",
                    "rationale": "Updated local section 4.2 budget only.",
                    "metric_bindings": [
                        {
                            "artifact_id": aid,
                            "metric_key": "continuum_budget",
                            "expected_stat_meaning": "point_estimate",
                            "expected_unit": "norm",
                        }
                    ],
                }
            ],
        )
    assert exc.value.code == "ERR_UNREVIEWED_COUPLED_CLAIMS"
    missing_ids = {item["claim_id"] for item in exc.value.details["unreviewed_claims"]}
    assert missing_ids == {"S41", "T3"}

    # Even if an agent tries to strip `shared_params` in the change payload, host ignores it and STILL blocks!
    with pytest.raises(UnreviewedCoupledClaimsError):
        svc.propose_revision(
            task_id="cross_sec_demo",
            summary="Attempt to strip shared_params during edit",
            changes=[
                {
                    "claim_id": "S42",
                    "action": "REVISE",
                    "shared_params": [],
                    "statement": "Altered S42 without siblings.",
                    "rationale": "Trying to bypass coupling.",
                    "metric_bindings": [
                        {
                            "artifact_id": aid,
                            "metric_key": "continuum_budget",
                            "expected_stat_meaning": "point_estimate",
                            "expected_unit": "norm",
                        }
                    ],
                }
            ],
        )

    # Including all coupled siblings (S41, S42, T3) in the same revision succeeds!
    prop = svc.propose_revision(
        task_id="cross_sec_demo",
        summary="Update S42 and reconcile coupled S41 and Table 3 under the same shared state",
        changes=[
            {
                "claim_id": "S42",
                "action": "REVISE",
                "statement": "Under the revised state, continuum budget holds only in the optically thick regime.",
                "rationale": "Updated S42 with full state cross-check.",
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "continuum_budget",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "norm",
                    }
                ],
            },
            {
                "claim_id": "S41",
                "action": "NARROW",
                "statement": "Back-substituting the revised state yields high line-center optical depth; thin-limit claim narrowed.",
                "rationale": "Reconciled S41 with the updated shared state.",
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "optical_depth_line",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "dimless",
                    }
                ],
            },
            {
                "claim_id": "T3",
                "action": "REVISE",
                "statement": "Table 3 updated to mark the denser state as requiring an optically thick treatment.",
                "rationale": "Synced Table 3 with Section 4.1 and 4.2.",
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "table3_pass_flag",
                        "expected_stat_meaning": "point_estimate",
                        "expected_unit": "flag",
                    }
                ],
            },
        ],
    )
    assert prop["status"] == "READY"
    commit = svc.commit_revision(proposal_id=prop["proposal_id"])
    assert commit["revision"] == 2
    assert commit["cross_section_audit_recommended"] is True
    assert "audit-pack" in commit["audit_hint"]


def test_summary_rollup_gate_and_optional_downstream_enforcement(tmp_path: Path) -> None:
    csv_path = _write_dummy_csv(tmp_path)
    svc = ClaimRevService(tmp_path / "store")
    svc.create_task(task_id="summary_demo", title="Summary roll-up sync demo")
    svc.ingest_data_batch(task_id="summary_demo", series_id="obs", file_path=csv_path)
    m_base = svc.import_baseline_metrics(
        task_id="summary_demo",
        title="Scores",
        series_id="obs",
        metrics={
            "narrow_slice_score": _metric("narrow_slice_score", "Narrow slice score", 7.40, unit="score"),
            "family_score": _metric("family_score", "Family score", 11.20, unit="score"),
        },
    )
    aid = m_base["artifact_id"]

    svc.import_initial_claims(
        task_id="summary_demo",
        summary="Detail + transitive summary claims",
        claims=[
            {
                "claim_id": "B1",
                "location": "Section 6.1",
                "claim_role": "detail",
                "statement": "Both models perform equally well on the narrow slice.",
                "data_series_ids": ["obs"],
                "scope": {"slice": "narrow"},
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
            {
                "claim_id": "B2",
                "location": "Section 6.2",
                "claim_role": "detail",
                "depends_on_claims": ["B1"],
                "statement": "Family-level comparison shows comparable scores (11.20).",
                "data_series_ids": ["obs"],
                "scope": {"slice": "family"},
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "family_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
            {
                "claim_id": "ABS",
                "location": "Abstract",
                "claim_role": "summary",
                "depends_on_claims": ["B1"],
                "statement": "Both models perform equally well across all slices.",
                "data_series_ids": ["obs"],
                "scope": {"surface": "abstract"},
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
            {
                "claim_id": "CONC",
                "location": "Conclusions",
                "claim_role": "summary",
                "depends_on_claims": ["B2"],  # Transitive through B1 -> B2 -> CONC!
                "statement": "In conclusion, both models perform equally well.",
                "data_series_ids": ["obs"],
                "scope": {"surface": "conclusions"},
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "family_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
        ],
    )

    # Non-mutating KEEP on B1 should NOT falsely trigger coupled review
    keep_prop = svc.propose_revision(
        task_id="summary_demo",
        summary="Re-verify B1 unchanged",
        changes=[
            {
                "claim_id": "B1",
                "action": "KEEP",
                "rationale": "Confirmed B1 unchanged.",
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            }
        ],
    )
    assert keep_prop["status"] == "READY"

    # Narrowing B1 without reviewing ABS and transitive CONC MUST fail!
    with pytest.raises(UnreviewedCoupledClaimsError) as exc1:
        svc.propose_revision(
            task_id="summary_demo",
            summary="Narrow Section 6.1 only",
            changes=[
                {
                    "claim_id": "B1",
                    "action": "NARROW",
                    "statement": "Models diverge on the narrow slice (7.40 vs 11.67).",
                    "rationale": "Narrow slice shows a gap.",
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                    ],
                }
            ],
        )
    assert {c["claim_id"] for c in exc1.value.details["unreviewed_claims"]} == {"ABS", "CONC"}

    # Reviewing B1 + ABS + CONC passes under default policy (B2 is non-summary detail)
    prop_ok = svc.propose_revision(
        task_id="summary_demo",
        summary="Narrow B1 and reconcile Abstract and Conclusions",
        changes=[
            {
                "claim_id": "B1",
                "action": "NARROW",
                "statement": "Models diverge on the narrow slice (7.40 vs 11.67).",
                "rationale": "Narrow slice differs.",
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
            {
                "claim_id": "ABS",
                "action": "NARROW",
                "statement": "Models match at family level but differ on the narrow slice.",
                "rationale": "Synced Abstract with Section 6.1.",
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
            {
                "claim_id": "CONC",
                "action": "NARROW",
                "statement": "Conclusions distinguish family-level parity from narrow-slice divergence.",
                "rationale": "Synced Conclusions with Section 6.1.",
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "family_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                ],
            },
        ],
    )
    assert prop_ok["status"] == "READY"

    # Enabling `enforce_downstream_review=True` additionally requires reviewing detail dependent B2
    svc.set_task_policy(task_id="summary_demo", policy={"enforce_downstream_review": True})
    with pytest.raises(UnreviewedCoupledClaimsError) as exc2:
        svc.propose_revision(
            task_id="summary_demo",
            summary="Narrow B1 with strict downstream review enabled",
            changes=[
                {
                    "claim_id": "B1",
                    "action": "NARROW",
                    "statement": "Narrowed B1.",
                    "rationale": "Test strict downstream mode.",
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                    ],
                },
                {
                    "claim_id": "ABS",
                    "action": "KEEP",
                    "rationale": "Abstract checked.",
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "narrow_slice_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                    ],
                },
                {
                    "claim_id": "CONC",
                    "action": "KEEP",
                    "rationale": "Conclusions checked.",
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "family_score", "expected_stat_meaning": "point_estimate", "expected_unit": "score"}
                    ],
                },
            ],
        )
    assert {c["claim_id"] for c in exc2.value.details["unreviewed_claims"]} == {"B2"}


# ---------------------------------------------------------------------------
# 2. Comparison-Basis & Unit Compatibility Guard
# ---------------------------------------------------------------------------


def test_comparison_group_blocks_incompatible_basis_and_units_and_allows_matched_basis(tmp_path: Path) -> None:
    csv_path = _write_dummy_csv(tmp_path)
    svc = ClaimRevService(tmp_path / "store")
    svc.create_task(task_id="basis_demo", title="Comparison basis guard demo")
    svc.ingest_data_batch(task_id="basis_demo", series_id="obs", file_path=csv_path)
    m = svc.import_baseline_metrics(
        task_id="basis_demo",
        title="Scatter metrics",
        series_id="obs",
        metrics={
            "model_intrinsic_scatter": _metric(
                "model_intrinsic_scatter",
                "Predicted model intrinsic scatter",
                0.071,
                unit="dex",
                stat_meaning="model_ensemble_sd",
                basis="intrinsic_noiseless",
            ),
            "obs_noisy_scatter": _metric(
                "obs_noisy_scatter",
                "Observed population scatter (with measurement noise)",
                0.064,
                unit="dex",
                stat_meaning="observed_sample_sd",
                basis="observed_with_noise",
            ),
            "obs_intrinsic_median": _metric(
                "obs_intrinsic_median",
                "Observed intrinsic scatter posterior median",
                0.046,
                unit="dex",
                stat_meaning="point_estimate_posterior_median",
                basis="intrinsic_noiseless",
            ),
            "obs_intrinsic_u95": _metric(
                "obs_intrinsic_u95",
                "Observed intrinsic scatter 95% upper bound",
                0.062,
                unit="dex",
                stat_meaning="one_sided_95_upper_bound",
                basis="intrinsic_noiseless",
            ),
            "other_unit_metric": _metric(
                "other_unit_metric",
                "Different unit metric",
                12.0,
                unit="pct",
                stat_meaning="point_estimate",
                basis="intrinsic_noiseless",
            ),
        },
    )
    aid = m["artifact_id"]

    # Case A: Comparing intrinsic_noiseless (0.071) vs observed_with_noise (0.064) in same group MUST FAIL!
    with pytest.raises(IncompatibleComparisonError) as exc_basis:
        svc.import_initial_claims(
            task_id="basis_demo",
            summary="Bad apples-to-oranges import",
            claims=[
                {
                    "claim_id": "C1",
                    "statement": "Model scatter (0.071 dex) is near observed scatter (0.064 dex).",
                    "data_series_ids": ["obs"],
                    "scope": {"check": "scatter"},
                    "metric_bindings": [
                        {
                            "artifact_id": aid,
                            "metric_key": "model_intrinsic_scatter",
                            "expected_stat_meaning": "model_ensemble_sd",
                            "expected_unit": "dex",
                            "comparison_group": "scatter_vs_obs",
                        },
                        {
                            "artifact_id": aid,
                            "metric_key": "obs_noisy_scatter",
                            "expected_stat_meaning": "observed_sample_sd",
                            "expected_unit": "dex",
                            "comparison_group": "scatter_vs_obs",
                        },
                    ],
                }
            ],
        )
    assert exc_basis.value.code == "ERR_INCOMPATIBLE_COMPARISON"
    assert exc_basis.value.details["reason"] == "BASIS_MISMATCH"

    # Case B: Attempting to override artifact basis in binding MUST FAIL!
    with pytest.raises(IncompatibleComparisonError) as exc_override:
        svc.import_initial_claims(
            task_id="basis_demo",
            summary="Attempt to forge basis label",
            claims=[
                {
                    "claim_id": "C1",
                    "statement": "Forged basis.",
                    "data_series_ids": ["obs"],
                    "scope": {"check": "scatter"},
                    "metric_bindings": [
                        {
                            "artifact_id": aid,
                            "metric_key": "obs_noisy_scatter",
                            "expected_stat_meaning": "observed_sample_sd",
                            "expected_unit": "dex",
                            "basis": "intrinsic_noiseless",
                        }
                    ],
                }
            ],
        )
    assert exc_override.value.details["reason"] == "BASIS_OVERRIDE_CONFLICT"

    # Case C: Unit mismatch in comparison_group MUST FAIL!
    with pytest.raises(IncompatibleComparisonError) as exc_unit:
        svc.import_initial_claims(
            task_id="basis_demo",
            summary="Unit mismatch",
            claims=[
                {
                    "claim_id": "C1",
                    "statement": "Mismatched units.",
                    "data_series_ids": ["obs"],
                    "scope": {"check": "scatter"},
                    "metric_bindings": [
                        {
                            "artifact_id": aid,
                            "metric_key": "model_intrinsic_scatter",
                            "expected_stat_meaning": "model_ensemble_sd",
                            "expected_unit": "dex",
                            "comparison_group": "bad_units",
                        },
                        {
                            "artifact_id": aid,
                            "metric_key": "other_unit_metric",
                            "expected_stat_meaning": "point_estimate",
                            "expected_unit": "pct",
                            "comparison_group": "bad_units",
                        },
                    ],
                }
            ],
        )
    assert exc_unit.value.details["reason"] == "UNIT_MISMATCH"

    # Case D: Comparing intrinsic_noiseless 0.071 against intrinsic_noiseless median 0.046 & 95% upper bound 0.062 PASSES!
    imp = svc.import_initial_claims(
        task_id="basis_demo",
        summary="Aligned intrinsic comparison",
        claims=[
            {
                "claim_id": "C1",
                "statement": "Model intrinsic scatter (0.071 dex) exceeds the empirical 95% intrinsic upper bound (0.062 dex; median 0.046 dex).",
                "data_series_ids": ["obs"],
                "scope": {"check": "scatter"},
                "metric_bindings": [
                    {
                        "artifact_id": aid,
                        "metric_key": "model_intrinsic_scatter",
                        "expected_stat_meaning": "model_ensemble_sd",
                        "expected_unit": "dex",
                        "expected_basis": "intrinsic_noiseless",
                        "comparison_group": "scatter_vs_obs",
                    },
                    {
                        "artifact_id": aid,
                        "metric_key": "obs_intrinsic_median",
                        "expected_stat_meaning": "point_estimate_posterior_median",
                        "expected_unit": "dex",
                        "expected_basis": "intrinsic_noiseless",
                        "comparison_group": "scatter_vs_obs",
                    },
                    {
                        "artifact_id": aid,
                        "metric_key": "obs_intrinsic_u95",
                        "expected_stat_meaning": "one_sided_95_upper_bound",
                        "expected_unit": "dex",
                        "expected_basis": "intrinsic_noiseless",
                        "comparison_group": "scatter_vs_obs",
                    },
                ],
            }
        ],
    )
    assert imp["revision"] == 1


# ---------------------------------------------------------------------------
# 3. Declarative Metric / Scope / Bound-Envelope Invariants
# ---------------------------------------------------------------------------


def test_declarative_invariants_block_floor_and_envelope_violations_and_cannot_be_stripped(tmp_path: Path) -> None:
    csv_path = _write_dummy_csv(tmp_path)
    svc = ClaimRevService(tmp_path / "store")
    svc.create_task(task_id="inv_demo", title="Invariants demo")
    svc.ingest_data_batch(task_id="inv_demo", series_id="obs", file_path=csv_path)
    m = svc.import_baseline_metrics(
        task_id="inv_demo",
        title="Table & summary bounds",
        series_id="obs",
        metrics={
            "cond_med_bad": _metric("cond_med_bad", "Unconditional median misfiled in conditional table", 0.0001, unit="frac"),
            "cond_med_good": _metric("cond_med_good", "Detection-conditioned median", 0.012, unit="frac"),
            "bound_single_param": _metric("bound_single_param", "Single-parameter upper bound", 0.071, unit="dex"),
            "bound_joint_grid": _metric("bound_joint_grid", "Joint covariance grid upper bound", 0.134, unit="dex"),
        },
    )
    aid = m["artifact_id"]

    # Case 1: Conditional table floor violation (0.0001 < 0.004) blocked at import!
    with pytest.raises(InvariantViolationError) as exc_floor:
        svc.import_initial_claims(
            task_id="inv_demo",
            summary="Bad conditional table value",
            claims=[
                {
                    "claim_id": "T2",
                    "location": "Table 2",
                    "statement": "Conditioned on detection (>= 0.004), median fraction is 0.0001.",
                    "data_series_ids": ["obs"],
                    "scope": {"detection_floor": 0.004},
                    "invariants": [
                        {
                            "name": "conditioned_on_detection_floor",
                            "lhs": "metric.cond_med_bad",
                            "op": "gte",
                            "rhs": "scope.detection_floor",
                            "message": "Detection-conditioned median cannot fall below detection_floor",
                        }
                    ],
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "cond_med_bad", "expected_stat_meaning": "point_estimate", "expected_unit": "frac"}
                    ],
                }
            ],
        )
    assert exc_floor.value.code == "ERR_INVARIANT_VIOLATION"
    assert exc_floor.value.details["invariant"] == "conditioned_on_detection_floor"

    # Case 2: Valid initial import with both conditional-floor and bound-envelope invariants
    svc.import_initial_claims(
        task_id="inv_demo",
        summary="Valid initial claims with invariants",
        claims=[
            {
                "claim_id": "T2",
                "location": "Table 2",
                "statement": "Conditioned on detection (>= 0.004), median fraction is 0.012.",
                "data_series_ids": ["obs"],
                "scope": {"detection_floor": 0.004},
                "invariants": [
                    {
                        "name": "conditioned_on_detection_floor",
                        "lhs": "min_bound_metric",
                        "op": "gte",
                        "rhs": "scope.detection_floor",
                    }
                ],
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "cond_med_good", "expected_stat_meaning": "point_estimate", "expected_unit": "frac"}
                ],
            },
            {
                "claim_id": "SUM1",
                "location": "Abstract",
                "claim_role": "summary",
                "statement": "All baseline upper bounds stay <= 0.14 dex (single-parameter 0.071; joint grid 0.134).",
                "data_series_ids": ["obs"],
                "scope": {"claimed_upper_bound": 0.14},
                "invariants": [
                    {
                        "name": "bound_envelope_monotonicity",
                        "lhs": "max_bound_metric",
                        "op": "lte",
                        "rhs": "scope.claimed_upper_bound",
                        "message": "Summary claimed_upper_bound must cover all underlying bound metrics (never round down)",
                    }
                ],
                "metric_bindings": [
                    {"artifact_id": aid, "metric_key": "bound_single_param", "expected_stat_meaning": "point_estimate", "expected_unit": "dex"},
                    {"artifact_id": aid, "metric_key": "bound_joint_grid", "expected_stat_meaning": "point_estimate", "expected_unit": "dex"},
                ],
            },
        ],
    )

    # Case 3: Trying to mentally round summary upper bound down to 0.10 (< 0.134) MUST FAIL!
    with pytest.raises(InvariantViolationError) as exc_env:
        svc.propose_revision(
            task_id="inv_demo",
            summary="Round summary upper bound down to 0.10 dex",
            changes=[
                {
                    "claim_id": "SUM1",
                    "action": "REVISE",
                    "statement": "Upper bounds are <= 0.10 dex.",
                    "rationale": "Attempting to round 0.134 down to 0.10.",
                    "scope": {"claimed_upper_bound": 0.10},
                    "invariants": [],  # Agent attempt to erase invariant must be ignored!
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "bound_single_param", "expected_stat_meaning": "point_estimate", "expected_unit": "dex"},
                        {"artifact_id": aid, "metric_key": "bound_joint_grid", "expected_stat_meaning": "point_estimate", "expected_unit": "dex"},
                    ],
                }
            ],
        )
    assert exc_env.value.code == "ERR_INVARIANT_VIOLATION"
    assert exc_env.value.details["lhs_value"] == pytest.approx(0.134)
    assert exc_env.value.details["rhs_value"] == pytest.approx(0.10)

    # Case 4: Trying to delete the referenced scope key fails closed (MISSING_SCOPE_KEY)
    with pytest.raises(InvariantViolationError) as exc_miss:
        svc.propose_revision(
            task_id="inv_demo",
            summary="Drop claimed_upper_bound from scope",
            changes=[
                {
                    "claim_id": "SUM1",
                    "action": "REVISE",
                    "statement": "Removed scope key.",
                    "rationale": "Testing fail-closed missing scope key.",
                    "scope": {},
                    "metric_bindings": [
                        {"artifact_id": aid, "metric_key": "bound_single_param", "expected_stat_meaning": "point_estimate", "expected_unit": "dex"},
                    ],
                }
            ],
        )
    assert exc_miss.value.details["reason"] == "MISSING_SCOPE_KEY"


# ---------------------------------------------------------------------------
# 4. Clean-Slate Zero-History Code-Blind `claimrev audit-pack`
# ---------------------------------------------------------------------------


def test_audit_pack_cli_is_zero_history_code_blind_and_includes_protocol(tmp_path: Path) -> None:
    data_csv = _write_dummy_csv(tmp_path, "obs.csv")
    manuscript = tmp_path / "draft_v2.md"
    manuscript.write_text("# Rendered Draft\n\nAll numbers are expanded for blind audit.\n", encoding="utf-8")

    manifest = {
        "task_id": "audit_pack_demo",
        "title": "Clean-Slate Audit Pack Demo",
        "shared_params": {
            "core_model_state": {"param_a": 10000, "param_b": 0.25},
        },
        "data_series": [
            {"series_id": "obs_csv", "file": str(data_csv), "vintage_tag": "v2026-12"}
        ],
        "inline_metrics": [
            {
                "id": "m_init",
                "series_id": "obs_csv",
                "title": "Verified table outputs",
                "metrics": {
                    "raw_internal_var_xyz_med": _metric(
                        "raw_internal_var_xyz_med",
                        "Detection-conditioned median fraction",
                        0.015,
                        unit="frac",
                        stat_meaning="conditional_median",
                        basis="conditioned_on_detection",
                    ),
                    "raw_internal_var_bound": _metric(
                        "raw_internal_var_bound",
                        "Joint upper envelope",
                        0.134,
                        unit="dex",
                        stat_meaning="one_sided_95_upper_bound",
                        basis="intrinsic_noiseless",
                    ),
                },
            }
        ],
        "claims": [
            {
                "claim_id": "D1",
                "location": "Table 2",
                "claim_role": "detail",
                "shared_params": ["core_model_state"],
                "statement": "Detection-conditioned median fraction is 0.015 (conditioned on >= 0.004).",
                "falsification_criteria": "Falls below 0.004 detection floor.",
                "data_series_ids": ["obs_csv"],
                "scope": {"detection_floor": 0.004},
                "invariants": [
                    {
                        "name": "floor_check",
                        "lhs": "metric.raw_internal_var_xyz_med",
                        "op": "gte",
                        "rhs": "scope.detection_floor",
                    }
                ],
                "metric_bindings": [
                    {
                        "metrics_id": "m_init",
                        "metric_key": "raw_internal_var_xyz_med",
                        "expected_stat_meaning": "conditional_median",
                        "expected_unit": "frac",
                    }
                ],
            },
            {
                "claim_id": "S1",
                "location": "Abstract",
                "claim_role": "summary",
                "depends_on_claims": ["D1"],
                "shared_params": ["core_model_state"],
                "statement": "Joint upper envelope remains <= 0.14 dex across all settings.",
                "data_series_ids": ["obs_csv"],
                "scope": {"claimed_upper_bound": 0.14},
                "invariants": [
                    {
                        "name": "envelope_check",
                        "lhs": "max_bound_metric",
                        "op": "lte",
                        "rhs": "scope.claimed_upper_bound",
                    }
                ],
                "metric_bindings": [
                    {
                        "metrics_id": "m_init",
                        "metric_key": "raw_internal_var_bound",
                        "expected_stat_meaning": "one_sided_95_upper_bound",
                        "expected_unit": "dex",
                    }
                ],
            },
        ],
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest), encoding="utf-8")

    store = tmp_path / "store"
    init_store_from_manifest(store, mpath, reset=True)
    svc = ClaimRevService(store)

    # Record a historical shock and commit a revision with unique historical markers
    shock = svc.ingest_shock(
        task_id="audit_pack_demo",
        shock_type="ADVERSARIAL_SHOCK",
        summary="SECRET_PRIOR_SHOCK_MARKER_999",
        content="Historical referee comment that must NOT leak into clean-slate audit pack.",
    )
    st = svc.get_task_state(task_id="audit_pack_demo")
    d1_aid = next(c for c in st["claims"] if c["claim_id"] == "D1")["bound_metrics"][0]["artifact_id"]
    prop = svc.propose_revision(
        task_id="audit_pack_demo",
        shock_artifact_id=shock["artifact_id"],
        summary="SECRET_PATCH_SUMMARY_777",
        changes=[
            {
                "claim_id": "D1",
                "action": "KEEP",
                "rationale": "SECRET_PATCH_RATIONALE_888",
                "metric_bindings": [
                    {
                        "artifact_id": d1_aid,
                        "metric_key": "raw_internal_var_xyz_med",
                        "expected_stat_meaning": "conditional_median",
                        "expected_unit": "frac",
                    }
                ],
            }
        ],
    )
    svc.commit_revision(proposal_id=prop["proposal_id"])

    # Export code-blind audit pack via CLI
    out_md = tmp_path / "audit_pack.md"
    rc = cli_main(
        [
            "--store",
            str(store),
            "audit-pack",
            "--task-id",
            "audit_pack_demo",
            "--manuscript",
            str(manuscript),
            "--out",
            str(out_md),
        ]
    )
    assert rc == 0
    md = out_md.read_text(encoding="utf-8")

    # Zero history guarantee
    assert "SECRET_PRIOR_SHOCK_MARKER_999" not in md
    assert "SECRET_PATCH_SUMMARY_777" not in md
    assert "SECRET_PATCH_RATIONALE_888" not in md

    # Code-blind guarantee: internal metric_key variable names hidden!
    assert "raw_internal_var_xyz_med" not in md
    assert "raw_internal_var_bound" not in md
    assert "Detection-conditioned median fraction" in md
    assert "conditioned_on_detection" in md
    assert "intrinsic_noiseless" in md

    # Cross-section structure + embedded A/B/C & Stopping Rule & Zero-Finding Honesty protocol
    assert "core_model_state" in md
    assert "Summary-Surface Alignment Map" in md
    assert "Category A" in md and "Category B" in md and "Category C" in md
    assert "READY_TO_FREEZE" in md
    assert "Zero-Finding Honesty" in md
    assert "Attached Rendered Manuscript (`draft_v2.md`)" in md
    assert "All numbers are expanded for blind audit." in md

    # Opt-in `--include-code-ids` exposes internal metric keys when explicitly requested
    res_with_ids = svc.export_audit_pack(task_id="audit_pack_demo", include_code_identifiers=True)
    assert res_with_ids["code_blind"] is False
    assert "raw_internal_var_xyz_med" in res_with_ids["markdown"]
