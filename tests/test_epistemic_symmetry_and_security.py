"""Tests for epistemic symmetry (anti-over-defense), sandbox isolation, and zero-plugin workflows.

Covers:
1. Anti-over-defense host guard (`ERR_UNGROUNDED_DEFENSE`): rejects recycled baseline artifacts,
   prior-revision defenses, stale-batch defenses, non-empirical links, and contradictory REFUTE+DEFENDS_AGAINST.
2. Mixed critique handling: revising a valid objection while defending an invalid one in the same proposal.
3. Neutral diagnostic confirmation: using `run_diagnostic` to verify and accept a valid critique.
4. Diagnostic sandbox security: strips host API-key env vars and stages read-only copies outside store/archive.
5. Zero-plugin generic CSV workflow: full ClaimRev lifecycle with an empty ComputationRegistry.
6. MCP server epistemic symmetry contract check.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest

from claimrev.computations import ComputationRegistry
from claimrev.errors import UngroundedDefenseError
from claimrev.examples.lrd_width.seed import (
    DEFAULT_DATA_PATH,
    DEFAULT_SERIES_ID,
    DEFAULT_TASK_ID,
    build_registry,
    seed_initial_report,
)
from claimrev.mcp_server import SERVER_INSTRUCTIONS, create_mcp_server
from claimrev.service import ClaimRevService


def _simple_diag_script(metric_key: str = "diag_val", val: float = 0.049) -> str:
    return f"""
import json, os
with open(os.environ["CLAIMREV_DATA_PATH"], "r", encoding="utf-8") as f:
    _ = f.read(64)
out = {{
    "metrics": {{
        {metric_key!r}: {{
            "metric_key": {metric_key!r},
            "label": "Fresh verification metric (n=29)",
            "value": {val},
            "display_value": "{val:.3f}",
            "unit": "dex",
            "stat_meaning": "ols_residual_sd",
            "sample_n": 29,
        }}
    }},
    "summary": {{"verified": True}},
}}
with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f)
"""


def test_over_defense_guard_rejects_recycled_stale_or_contradictory_defenses(tmp_path: Path) -> None:
    seed_initial_report(tmp_path)
    svc = ClaimRevService(tmp_path, registry=build_registry())
    st = svc.get_task_state(task_id=DEFAULT_TASK_ID)
    c1 = next(c for c in st["claims"] if c["claim_id"] == "C1")
    baseline_art = c1["bound_metrics"][0]["artifact_id"]

    shock = svc.ingest_shock(
        task_id=DEFAULT_TASK_ID,
        shock_type="ADVERSARIAL_SHOCK",
        summary="New statistical critique on C1",
        content="Reviewer questions whether C1 holds under an alternative residual specification.",
    )

    # 1. Recycling pre-existing Rev 1 baseline artifact as DEFENDS_AGAINST MUST FAIL
    with pytest.raises(UngroundedDefenseError) as exc1:
        svc.propose_revision(
            task_id=DEFAULT_TASK_ID,
            shock_artifact_id=shock["artifact_id"],
            summary="Attempt lazy defense by recycling baseline artifact",
            changes=[
                {
                    "claim_id": "C1",
                    "action": "KEEP",
                    "rationale": "Original baseline already looked fine so we reject the critique.",
                    "evidence_links": [
                        {
                            "artifact_id": baseline_art,
                            "relation": "DEFENDS_AGAINST",
                            "rationale": "Recycled baseline metric",
                        }
                    ],
                }
            ],
        )
    assert exc1.value.code == "ERR_UNGROUNDED_DEFENSE"
    assert exc1.value.details["reason"] == "RECYCLED_PRIOR_ARTIFACT"

    # 2. Citing an EXTERNAL_SHOCK artifact as DEFENDS_AGAINST MUST FAIL
    with pytest.raises(UngroundedDefenseError) as exc2:
        svc.propose_revision(
            task_id=DEFAULT_TASK_ID,
            shock_artifact_id=shock["artifact_id"],
            summary="Attempt defense citing shock text",
            changes=[
                {
                    "claim_id": "C1",
                    "action": "KEEP",
                    "rationale": "Citing shock text as defense.",
                    "evidence_links": [
                        {
                            "artifact_id": shock["artifact_id"],
                            "relation": "DEFENDS_AGAINST",
                            "rationale": "Non-empirical shock artifact",
                        }
                    ],
                }
            ],
        )
    assert exc2.value.code == "ERR_UNGROUNDED_DEFENSE"

    # 3. Fresh diagnostic run succeeds for Rev 2, then CANNOT be recycled for Rev 3
    fresh_diag = svc.run_diagnostic(
        task_id=DEFAULT_TASK_ID,
        title="Fresh residual verification against Critique 1",
        script_source=_simple_diag_script("diag_rev2", 0.049),
    )

    # 3a. Contradictory REFUTE + DEFENDS_AGAINST MUST FAIL even with fresh artifact
    with pytest.raises(UngroundedDefenseError) as exc3:
        svc.propose_revision(
            task_id=DEFAULT_TASK_ID,
            shock_artifact_id=shock["artifact_id"],
            summary="Contradictory REFUTE + DEFENDS_AGAINST",
            changes=[
                {
                    "claim_id": "C1",
                    "action": "REFUTE",
                    "reopen_conditions": "Only if replicated.",
                    "rationale": "Contradictory status.",
                    "evidence_links": [
                        {
                            "artifact_id": fresh_diag["artifact_id"],
                            "relation": "DEFENDS_AGAINST",
                            "rationale": "Contradiction",
                        }
                    ],
                }
            ],
        )
    assert exc3.value.code == "ERR_UNGROUNDED_DEFENSE"

    # 3b. Valid defense with fresh diagnostic commits Rev 2
    prop2 = svc.propose_revision(
        task_id=DEFAULT_TASK_ID,
        shock_artifact_id=shock["artifact_id"],
        summary="Fresh diagnostic refutes Critique 1",
        changes=[
            {
                "claim_id": "C1",
                "action": "KEEP",
                "rationale": "Fresh diagnostic verified residual scatter is 0.049 dex.",
                "metric_bindings": [
                    {
                        "artifact_id": fresh_diag["artifact_id"],
                        "metric_key": "diag_rev2",
                        "expected_stat_meaning": "ols_residual_sd",
                        "expected_unit": "dex",
                    }
                ],
                "evidence_links": [
                    {
                        "artifact_id": fresh_diag["artifact_id"],
                        "relation": "DEFENDS_AGAINST",
                        "rationale": "Fresh check falsified Critique 1",
                    }
                ],
            }
        ],
    )
    commit2 = svc.commit_revision(proposal_id=prop2["proposal_id"])
    assert commit2["revision"] == 2

    # 4. New Critique 2 arrives at Rev 2: recycling Rev 2's defense artifact MUST FAIL
    shock2 = svc.ingest_shock(
        task_id=DEFAULT_TASK_ID,
        shock_type="ADVERSARIAL_SHOCK",
        summary="Second independent critique on C1",
        content="Another reviewer raises a distinct concern.",
    )
    with pytest.raises(UngroundedDefenseError) as exc4:
        svc.propose_revision(
            task_id=DEFAULT_TASK_ID,
            shock_artifact_id=shock2["artifact_id"],
            summary="Attempt to recycle Rev 2 defense against Critique 2",
            changes=[
                {
                    "claim_id": "C1",
                    "action": "KEEP",
                    "rationale": "Reusing prior revision defense.",
                    "evidence_links": [
                        {
                            "artifact_id": fresh_diag["artifact_id"],
                            "relation": "DEFENDS_AGAINST",
                            "rationale": "Recycled Rev 2 defense",
                        }
                    ],
                }
            ],
        )
    assert exc4.value.code == "ERR_UNGROUNDED_DEFENSE"

    # 5. Artifact computed on a superseded data batch CANNOT be used as DEFENDS_AGAINST
    diag_before_swap = svc.run_diagnostic(
        task_id=DEFAULT_TASK_ID,
        title="Diagnostic on old batch before new batch arrives",
        script_source=_simple_diag_script("diag_old_batch", 0.051),
    )
    raw = json.loads(DEFAULT_DATA_PATH.read_text(encoding="utf-8"))
    raw["single_gaussian"][0]["broad_SNR"] = float(raw["single_gaussian"][0]["broad_SNR"]) + 0.02
    new_batch_file = tmp_path / "batch_new.json"
    new_batch_file.write_text(json.dumps(raw), encoding="utf-8")
    svc.ingest_data_batch(task_id=DEFAULT_TASK_ID, series_id=DEFAULT_SERIES_ID, file_path=new_batch_file)

    with pytest.raises(UngroundedDefenseError) as exc5:
        svc.propose_revision(
            task_id=DEFAULT_TASK_ID,
            shock_artifact_id=shock2["artifact_id"],
            summary="Attempt defense using stale data batch diagnostic",
            changes=[
                {
                    "claim_id": "C1",
                    "action": "KEEP",
                    "rationale": "Using pre-swap calculation.",
                    "evidence_links": [
                        {
                            "artifact_id": diag_before_swap["artifact_id"],
                            "relation": "DEFENDS_AGAINST",
                            "rationale": "Stale batch artifact",
                        }
                    ],
                }
            ],
        )
    assert exc5.value.code == "ERR_UNGROUNDED_DEFENSE"
    assert exc5.value.details["reason"] == "STALE_DEFENSE_BATCH"


def test_mixed_critique_defends_invalid_part_and_narrows_valid_part_in_same_proposal(tmp_path: Path) -> None:
    """When a single critique is partially wrong (on C1) and partially right (on C2),
    claimrev must cleanly support defending C1 while narrowing C2 in the same revision.
    """
    seed_initial_report(tmp_path)
    svc = ClaimRevService(tmp_path, registry=build_registry())

    shock = svc.ingest_shock(
        task_id=DEFAULT_TASK_ID,
        shock_type="ADVERSARIAL_SHOCK",
        summary="Mixed reviewer critique: challenges both C1 residual scatter and C2 extreme-value robustness",
        content="Both C1 and C2 should be withdrawn: C1 ignores raw scatter and C2 fails when dropping the 2 widest comparison objects.",
    )
    diag_c1 = svc.run_diagnostic(
        task_id=DEFAULT_TASK_ID,
        title="Verify C1 residual scatter neutrally",
        script_source=_simple_diag_script("c1_ols_resid_sd", 0.049),
    )
    check_c2 = svc.run_computation(
        task_id=DEFAULT_TASK_ID,
        computation_name="lrd_width_sensitivity",
        series_id=DEFAULT_SERIES_ID,
        params={"width_measure": "single_gaussian", "broad_snr_min": 5, "drop_comparison_widest_k": 2},
    )

    prop = svc.propose_revision(
        task_id=DEFAULT_TASK_ID,
        shock_artifact_id=shock["artifact_id"],
        summary="Mixed critique resolved: defend C1 with fresh diagnostic and narrow C2 under outlier sensitivity.",
        changes=[
            {
                "claim_id": "C1",
                "action": "KEEP",
                "rationale": "Fresh residual verification confirms high-precision scatter stays 0.049 dex; the critique on C1 is refuted.",
                "metric_bindings": [
                    {
                        "artifact_id": diag_c1["artifact_id"],
                        "metric_key": "c1_ols_resid_sd",
                        "expected_stat_meaning": "ols_residual_sd",
                        "expected_unit": "dex",
                    }
                ],
                "evidence_links": [
                    {
                        "artifact_id": diag_c1["artifact_id"],
                        "relation": "DEFENDS_AGAINST",
                        "rationale": "Fresh residual test refutes critique on C1",
                    }
                ],
            },
            {
                "claim_id": "C2",
                "action": "NARROW",
                "statement": "Group scatter difference is sensitive to the two widest comparison objects and cannot exclude zero once they are removed.",
                "rationale": "Dropping the two widest comparison sources shifts the 95% credible interval to cross zero, so the critique on C2 has merit.",
                "metric_bindings": [
                    {
                        "artifact_id": check_c2["artifact_id"],
                        "metric_key": "sigma_diff_ci95",
                        "expected_stat_meaning": "central_95_credible_interval",
                        "expected_unit": "dex",
                    }
                ],
                "evidence_links": [
                    {
                        "artifact_id": check_c2["artifact_id"],
                        "relation": "REFUTES",
                        "rationale": "Sensitivity check confirms C2 is fragile to the two widest comparison points",
                    }
                ],
            },
        ],
    )
    assert prop["status"] == "READY"
    commit = svc.commit_revision(proposal_id=prop["proposal_id"])
    assert commit["revision"] == 2

    st = svc.get_task_state(task_id=DEFAULT_TASK_ID)
    by_id = {c["claim_id"]: c for c in st["claims"]}
    assert by_id["C1"]["action_taken"] == "KEEP"
    assert by_id["C1"]["status"] == "ACTIVE"
    assert by_id["C2"]["action_taken"] == "NARROW"
    assert by_id["C2"]["status"] == "NARROWED"

    html_text = Path(commit["exports"]["html_path"]).read_text(encoding="utf-8")
    assert "捍卫原结论 · 已驳回质疑" in html_text
    assert "sensitive to the two widest comparison objects" in html_text


def test_diagnostic_sandbox_strips_secrets_and_protects_archive_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_initial_report(tmp_path)
    svc = ClaimRevService(tmp_path, registry=build_registry())

    # Inject sensitive host env vars that MUST NOT leak into diagnostic subprocess
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-deepseek-do-not-leak")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai-do-not-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-anthropic-do-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-do-not-leak")

    # Record archive file hash before running diagnostic
    archive_files = list((tmp_path / "archive").rglob("*.json"))
    assert archive_files
    before_hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in archive_files}

    probe_script = f"""
import json, os
from pathlib import Path

leaked = [
    k for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY")
    if k in os.environ
]
data_path = Path(os.environ["CLAIMREV_DATA_PATH"]).resolve()
archive_dir = Path({str((tmp_path / 'archive').resolve())!r}).resolve()
in_archive = archive_dir in data_path.parents

write_blocked = False
try:
    with open(data_path, "a", encoding="utf-8") as f:
        f.write("TAMPER")
except PermissionError:
    write_blocked = True

out = {{
    "metrics": {{
        "leaked_secret_count": {{
            "metric_key": "leaked_secret_count",
            "label": "Leaked host secret count",
            "value": len(leaked),
            "display_value": str(len(leaked)),
            "unit": "count",
            "stat_meaning": "exact_count",
            "sample_n": 4,
        }},
        "data_in_archive_dir": {{
            "metric_key": "data_in_archive_dir",
            "label": "Whether CLAIMREV_DATA_PATH exposes store archive path",
            "value": 1 if in_archive else 0,
            "display_value": "1" if in_archive else "0",
            "unit": "flag",
            "stat_meaning": "boolean_indicator",
            "sample_n": 1,
        }},
        "readonly_write_blocked": {{
            "metric_key": "readonly_write_blocked",
            "label": "Whether mutating CLAIMREV_DATA_PATH raised PermissionError",
            "value": 1 if write_blocked else 0,
            "display_value": "1" if write_blocked else "0",
            "unit": "flag",
            "stat_meaning": "boolean_indicator",
            "sample_n": 1,
        }},
    }},
    "summary": {{"leaked": leaked, "data_path": str(data_path)}},
}}
with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f)
"""
    res = svc.run_diagnostic(
        task_id=DEFAULT_TASK_ID,
        title="Verify env stripping and read-only staged data isolation",
        script_source=probe_script,
    )
    assert res["metrics"]["leaked_secret_count"]["value"] == 0
    assert res["metrics"]["data_in_archive_dir"]["value"] == 0
    assert res["metrics"]["readonly_write_blocked"]["value"] == 1

    # Confirm all original archive files remain byte-for-byte identical
    for p_str, orig_sha in before_hashes.items():
        assert hashlib.sha256(Path(p_str).read_bytes()).hexdigest() == orig_sha


def test_zero_plugin_generic_csv_workflow_end_to_end(tmp_path: Path) -> None:
    """Proves claimrev works end-to-end on arbitrary user CSV data with ZERO domain plugins."""
    store_dir = tmp_path / "generic_store"
    svc = ClaimRevService(store_dir, registry=ComputationRegistry())

    svc.create_task(
        task_id="ab_checkout",
        title="Checkout Conversion Experiment",
        description="Generic zero-plugin CSV experiment ledger",
    )

    # Batch 1 CSV: treatment clearly beats control (+4.0 pp)
    csv_v1 = tmp_path / "ab_v1.csv"
    with open(csv_v1, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "users", "conversions"])
        w.writerow(["control", 1000, 100])
        w.writerow(["treatment", 1000, 140])

    svc.ingest_data_batch(
        task_id="ab_checkout",
        series_id="checkout_ab_csv",
        file_path=csv_v1,
        vintage_tag="week-1",
    )

    calc_script = """
import csv, json, os
rows = {}
with open(os.environ["CLAIMREV_DATA_PATH"], newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        rows[r["group"]] = (int(r["users"]), int(r["conversions"]))
c_n, c_k = rows["control"]
t_n, t_k = rows["treatment"]
lift_pp = (t_k / t_n - c_k / c_n) * 100.0
out = {
    "metrics": {
        "conversion_lift_pp": {
            "metric_key": "conversion_lift_pp",
            "label": "Treatment vs Control conversion lift (percentage points)",
            "value": round(lift_pp, 2),
            "display_value": f"{lift_pp:+.2f}",
            "unit": "pp",
            "stat_meaning": "absolute_rate_difference",
            "sample_n": c_n + t_n,
        }
    },
    "summary": {"control_rate": c_k / c_n, "treatment_rate": t_k / t_n},
}
with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f)
"""
    base_diag = svc.run_diagnostic(
        task_id="ab_checkout",
        title="Baseline Week-1 conversion lift",
        series_id="checkout_ab_csv",
        script_source=calc_script,
    )
    assert base_diag["metrics"]["conversion_lift_pp"]["value"] == 4.0

    svc.import_initial_claims(
        task_id="ab_checkout",
        summary="Initial Week-1 experiment report",
        claims=[
            {
                "claim_id": "M1",
                "location": "Executive Summary",
                "statement": "The new checkout flow lifts conversion by +4.00 percentage points over control.",
                "scope": {"min_experiment_days": 7, "exclude_bots": True},
                "data_series_ids": ["checkout_ab_csv"],
                "metric_bindings": [
                    {
                        "artifact_id": base_diag["artifact_id"],
                        "metric_key": "conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            }
        ],
    )

    # New data batch arrives (Week-2 full data: lift drops to +0.50 pp)
    csv_v2 = tmp_path / "ab_v2.csv"
    with open(csv_v2, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["group", "users", "conversions"])
        w.writerow(["control", 2000, 210])
        w.writerow(["treatment", 2000, 220])

    svc.ingest_data_batch(
        task_id="ab_checkout",
        series_id="checkout_ab_csv",
        file_path=csv_v2,
        vintage_tag="week-2",
    )
    w2_diag = svc.run_diagnostic(
        task_id="ab_checkout",
        title="Week-2 conversion lift recomputation",
        series_id="checkout_ab_csv",
        script_source=calc_script,
    )
    assert w2_diag["metrics"]["conversion_lift_pp"]["value"] == 0.5

    # Propose autonomous update (no default scope change) -> READY -> Rev 2
    prop = svc.propose_revision(
        task_id="ab_checkout",
        summary="Week-2 data narrows checkout conversion lift from +4.00 pp to +0.50 pp.",
        changes=[
            {
                "claim_id": "M1",
                "action": "NARROW",
                "statement": "With full Week-2 traffic, checkout conversion lift narrowed to +0.50 percentage points.",
                "rationale": "Adding Week-2 traffic reduced the observed lift from +4.00 pp to +0.50 pp.",
                "metric_bindings": [
                    {
                        "artifact_id": w2_diag["artifact_id"],
                        "metric_key": "conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
                "evidence_links": [
                    {
                        "artifact_id": w2_diag["artifact_id"],
                        "relation": "REFUTES",
                        "rationale": "Week-2 data shows the +4.00 pp gain did not persist",
                    }
                ],
            }
        ],
    )
    assert prop["status"] == "READY"
    commit = svc.commit_revision(proposal_id=prop["proposal_id"])
    assert commit["revision"] == 2

    # Proposing a permanent default scope change (min_experiment_days: 7 -> 30) triggers human gate!
    prop_scope = svc.propose_revision(
        task_id="ab_checkout",
        summary="Extend permanent default evaluation window to 30 days",
        changes=[
            {
                "claim_id": "M1",
                "action": "REVISE",
                "statement": "Checkout evaluation requires a 30-day window before readout.",
                "rationale": "Stakeholder requested extending default minimum experiment duration from 7 to 30 days.",
                "scope": {"min_experiment_days": 30, "exclude_bots": True},
                "metric_bindings": [
                    {
                        "artifact_id": w2_diag["artifact_id"],
                        "metric_key": "conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            }
        ],
    )
    assert prop_scope["status"] == "AWAITING_DECISION"
    assert prop_scope["reason_code"] == "UNAPPROVED_SCOPE_SHIFT"

    # Out-of-band human approval commits Rev 3
    resolved = svc.resolve_decision(
        decision_id=prop_scope["decision_id"],
        selected_option="approve_scope_change",
        resolved_by="human-cli",
        auto_commit=True,
    )
    assert resolved["committed_revision"] == 3


def test_mcp_instructions_enforce_epistemic_symmetry(tmp_path: Path) -> None:
    """Ensure MCP server instructions explicitly guard against BOTH sycophancy and over-defense."""
    assert "Anti-Sycophancy" in SERVER_INSTRUCTIONS
    assert "Anti-Over-Defense" in SERVER_INSTRUCTIONS
    assert "ERR_UNGROUNDED_DEFENSE" in SERVER_INSTRUCTIONS
    assert "mixed/partial critiques" in SERVER_INSTRUCTIONS

    server = create_mcp_server(tmp_path)
    assert server is not None
