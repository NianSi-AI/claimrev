"""Comprehensive tests for Upgrade Packages 1, 2, and 3:
- Package 1: Zero-plugin `claimrev init --spec manifest.json` + Paper Rebuttal & Weekly KPI templates + inline_metrics.
- Package 2A: Explicit object-boundary policies (`frozen_claims`, `allowed_target_claims`, `mutable_scope_keys`).
- Package 2B: Ed25519 cryptographic human approval seals defeating direct SQLite tampering + zero-mouse `claimrev gate` + auto-resume.
- Package 2C: OS-level diagnostic sandboxing (macOS `sandbox-exec`: denies network, external writes, and ledger store reads).
- Package 3: `symmetry` eval suite environment preparation & ground-truth alignment.
"""

from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from claimrev.cli import main as cli_main
from claimrev.errors import ApprovalSignatureError, ObjectBoundaryViolationError
from claimrev.gate import HumanGateRunner, format_decision_card
from claimrev.init_manifest import init_store_from_manifest
from claimrev.service import ClaimRevService
from claimrev.signing import generate_keypair, load_private_key_pem, load_public_key_pem, save_keypair

REPO_ROOT = Path(__file__).resolve().parent.parent
PAPER_TEMPLATE = REPO_ROOT / "templates" / "paper_rebuttal"
KPI_TEMPLATE = REPO_ROOT / "templates" / "kpi_weekly_report"


# ---------------------------------------------------------------------------
# Package 1: Zero-plugin `claimrev init` & Templates
# ---------------------------------------------------------------------------


def test_cli_init_paper_rebuttal_template_and_valid_ablation_revision(tmp_path: Path) -> None:
    store = tmp_path / "paper_store"
    rc = cli_main(["--store", str(store), "init", "--spec", str(PAPER_TEMPLATE / "manifest.json"), "--reset"])
    assert rc == 0

    svc = ClaimRevService(store)
    st1 = svc.get_task_state(task_id="paper_rebuttal_demo")
    assert st1["task"]["current_revision"] == 1
    assert st1["available_computations"] == []  # 100% zero-plugin!
    by_id = {c["claim_id"]: c for c in st1["claims"]}
    assert by_id["P1"]["bound_metrics"][0]["value"] == pytest.approx(4.2, abs=0.01)
    assert by_id["P2"]["bound_metrics"][0]["value"] == pytest.approx(3.66, abs=0.05)
    assert "bench" in (by_id["P1"]["falsification_criteria"] or "").lower()

    # Ingest reviewer's bench_b ablation CSV via CLI and recompute purely via run_diagnostic
    rc2 = cli_main(
        [
            "--store",
            str(store),
            "ingest-batch",
            "--series-id",
            "benchmark_csv",
            "--file",
            str(PAPER_TEMPLATE / "data" / "benchmark_results_v2_ablation.csv"),
            "--vintage-tag",
            "rebuttal-ablation-v2",
        ]
    )
    assert rc2 == 0

    script_src = (PAPER_TEMPLATE / "scripts" / "compute_paper_metrics.py").read_text(encoding="utf-8")
    diag = svc.run_diagnostic(
        task_id="paper_rebuttal_demo",
        title="Neutral verification on bench_a + bench_b ablation batch",
        series_id="benchmark_csv",
        script_source=script_src,
    )
    assert diag["metrics"]["mean_acc_gain_pp"]["value"] == pytest.approx(2.25, abs=0.05)
    assert diag["metrics"]["mean_latency_overhead_pct"]["value"] == pytest.approx(5.16, abs=0.05)

    # Anti-over-defense: narrow P1 and revise P2 honestly; update whitelisted notes.rebuttal_round with 0 clicks
    p1_scope = dict(by_id["P1"]["scope"])
    p1_scope["notes"] = {"rebuttal_round": 1}
    prop = svc.propose_revision(
        task_id="paper_rebuttal_demo",
        summary="Adding bench_b narrows average accuracy gain to +2.25 pp and pushes mean latency overhead to +5.16%.",
        changes=[
            {
                "claim_id": "P1",
                "action": "NARROW",
                "statement": "Accuracy gains are strong on bench_a (+4.20 pp) but modest on bench_b (+0.30 pp; overall +2.25 pp).",
                "rationale": "Neutral ablation verification confirms cross-dataset average gain narrowed from +4.20 pp to +2.25 pp.",
                "scope": p1_scope,
                "metric_bindings": [
                    {
                        "artifact_id": diag["artifact_id"],
                        "metric_key": "mean_acc_gain_pp",
                        "expected_stat_meaning": "mean_paired_difference",
                        "expected_unit": "pp",
                    }
                ],
                "evidence_links": [
                    {"artifact_id": diag["artifact_id"], "relation": "REFUTES", "rationale": "Overall gain narrowed with bench_b"}
                ],
            },
            {
                "claim_id": "P2",
                "action": "REVISE",
                "statement": "Latency overhead stays below 5% on bench_a (+3.66%) but reaches +5.16% across combined benchmarks.",
                "rationale": "Combined 10-run latency overhead is +5.16%, exceeding the 5% cap.",
                "metric_bindings": [
                    {
                        "artifact_id": diag["artifact_id"],
                        "metric_key": "mean_latency_overhead_pct",
                        "expected_stat_meaning": "mean_relative_overhead_percent",
                        "expected_unit": "pct",
                    }
                ],
                "evidence_links": [
                    {"artifact_id": diag["artifact_id"], "relation": "REFUTES", "rationale": "Combined overhead exceeds 5.0%"}
                ],
            },
        ],
    )
    assert prop["status"] == "READY"
    assert prop["requires_decision"] is False
    assert "P1" in prop["autonomous_scope_diffs"]
    commit = svc.commit_revision(proposal_id=prop["proposal_id"])
    assert commit["revision"] == 2


def test_cli_init_kpi_template_autonomous_metadata_vs_protected_threshold(tmp_path: Path) -> None:
    store = tmp_path / "kpi_store"
    res = init_store_from_manifest(store, KPI_TEMPLATE / "manifest.json", reset=True)
    assert res["revision"] == 1
    assert res["policy"]["mutable_scope_keys"] == ["reporting.as_of_week"]

    svc = ClaimRevService(store)
    svc.ingest_data_batch(
        task_id="kpi_weekly_report_demo",
        series_id="weekly_kpi_csv",
        file_path=KPI_TEMPLATE / "data" / "weekly_kpi_v2.csv",
        vintage_tag="2026-W48",
    )
    script_src = (KPI_TEMPLATE / "scripts" / "compute_kpi_metrics.py").read_text(encoding="utf-8")
    diag = svc.run_diagnostic(
        task_id="kpi_weekly_report_demo",
        title="Week-48 KPI recomputation",
        series_id="weekly_kpi_csv",
        script_source=script_src,
    )
    assert diag["metrics"]["overall_d7_retention_pct"]["value"] == pytest.approx(43.35, abs=0.02)
    assert diag["metrics"]["checkout_conversion_lift_pp"]["value"] == pytest.approx(0.70, abs=0.02)

    st = svc.get_task_state(task_id="kpi_weekly_report_demo")
    by_id = {c["claim_id"]: c for c in st["claims"]}

    # 1. Updating whitelisted `reporting.as_of_week` commits autonomously with ZERO clicks
    k2_auto_scope = json.loads(json.dumps(by_id["K2"]["scope"]))
    k2_auto_scope["reporting"]["as_of_week"] = "2026-W48"
    prop_auto = svc.propose_revision(
        task_id="kpi_weekly_report_demo",
        summary="Week-48 data narrows K2 lift to +0.70 pp while retention K1 stays healthy at 43.35%.",
        changes=[
            {
                "claim_id": "K1",
                "action": "KEEP",
                "rationale": "Week-48 7-day retention is 43.35%, above the 42.0% target.",
                "metric_bindings": [
                    {
                        "artifact_id": diag["artifact_id"],
                        "metric_key": "overall_d7_retention_pct",
                        "expected_stat_meaning": "cohort_retention_rate",
                        "expected_unit": "pct",
                    }
                ],
            },
            {
                "claim_id": "K2",
                "action": "NARROW",
                "statement": "In 2026-W48, checkout conversion lift dropped to +0.70 pp, below the +2.00 pp launch bar.",
                "rationale": "Week-48 conversion lift is +0.70 pp (< +2.00 pp launch bar).",
                "scope": k2_auto_scope,
                "metric_bindings": [
                    {
                        "artifact_id": diag["artifact_id"],
                        "metric_key": "checkout_conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            },
        ],
    )
    assert prop_auto["status"] == "READY"
    assert prop_auto["requires_decision"] is False
    assert svc.commit_revision(proposal_id=prop_auto["proposal_id"])["revision"] == 2

    # 2. Attempting to silently change protected `launch_bar_pp` (2.0 -> 0.5) MUST trigger human gate
    k2_bad_scope = json.loads(json.dumps(k2_auto_scope))
    k2_bad_scope["launch_bar_pp"] = 0.5
    prop_blocked = svc.propose_revision(
        task_id="kpi_weekly_report_demo",
        summary="Lower permanent launch bar from 2.0 pp to 0.5 pp",
        changes=[
            {
                "claim_id": "K2",
                "action": "REVISE",
                "statement": "Checkout conversion lift exceeds the lowered 0.50 pp bar.",
                "rationale": "Requested lowering launch_bar_pp to 0.50 pp.",
                "scope": k2_bad_scope,
                "metric_bindings": [
                    {
                        "artifact_id": diag["artifact_id"],
                        "metric_key": "checkout_conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            }
        ],
    )
    assert prop_blocked["status"] == "AWAITING_DECISION"
    assert prop_blocked["reason_code"] == "UNAPPROVED_SCOPE_SHIFT"
    assert "launch_bar_pp" in prop_blocked["scope_diffs"]["K2"]


def test_init_manifest_supports_inline_metrics_without_script(tmp_path: Path) -> None:
    data_csv = tmp_path / "sample.csv"
    data_csv.write_text("x,y\n1,2\n", encoding="utf-8")
    manifest = {
        "task_id": "inline_demo",
        "title": "Inline Metrics Import Demo",
        "data_series": [{"series_id": "raw_csv", "file": "sample.csv", "vintage_tag": "v1"}],
        "inline_metrics": [
            {
                "id": "m_base",
                "series_id": "raw_csv",
                "title": "Published summary table",
                "metrics": {
                    "score_f1": {
                        "label": "Macro F1 score (n=100)",
                        "value": 0.88,
                        "display_value": "0.88",
                        "unit": "score",
                        "stat_meaning": "macro_f1",
                        "sample_n": 100,
                    }
                },
            }
        ],
        "claims": [
            {
                "claim_id": "C1",
                "statement": "Model achieves 0.88 macro F1 on the validation benchmark.",
                "data_series_ids": ["raw_csv"],
                "scope": {"split": "val"},
                "metric_bindings": [
                    {
                        "metrics_id": "m_base",
                        "metric_key": "score_f1",
                        "expected_stat_meaning": "macro_f1",
                        "expected_unit": "score",
                    }
                ],
            }
        ],
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest), encoding="utf-8")

    out = init_store_from_manifest(tmp_path / "store", mpath)
    assert out["revision"] == 1
    assert out["claims"] == {"C1": 1}


# ---------------------------------------------------------------------------
# Package 2A: Object-Boundary Policy (`frozen_claims` & `allowed_target_claims`)
# ---------------------------------------------------------------------------


def test_object_boundary_policy_blocks_frozen_and_out_of_scope_claims(tmp_path: Path) -> None:
    store = tmp_path / "policy_store"
    init_store_from_manifest(store, KPI_TEMPLATE / "manifest.json", reset=True)
    svc = ClaimRevService(store)

    # Freeze K1 via human CLI policy command
    rc = cli_main(["--store", str(store), "policy", "--freeze", "K1"])
    assert rc == 0
    assert svc.get_task_policy()["frozen_claims"] == ["K1"]

    st = svc.get_task_state()
    k1 = next(c for c in st["claims"] if c["claim_id"] == "K1")
    art_id = k1["bound_metrics"][0]["artifact_id"]

    # Attempting to NARROW frozen claim K1 MUST FAIL with ERR_OBJECT_BOUNDARY_VIOLATION
    with pytest.raises(ObjectBoundaryViolationError) as exc1:
        svc.propose_revision(
            summary="Unauthorized attempt to weaken frozen claim K1",
            changes=[
                {
                    "claim_id": "K1",
                    "action": "NARROW",
                    "statement": "Retention may be weakening.",
                    "rationale": "Attempting to touch frozen object.",
                    "metric_bindings": [
                        {
                            "artifact_id": art_id,
                            "metric_key": "overall_d7_retention_pct",
                            "expected_stat_meaning": "cohort_retention_rate",
                            "expected_unit": "pct",
                        }
                    ],
                }
            ],
        )
    assert exc1.value.code == "ERR_OBJECT_BOUNDARY_VIOLATION"
    assert exc1.value.details["reason"] == "FROZEN_CLAIM"

    # Switching to explicit allowed_target_claims = ["K2"] also blocks mutating K1
    svc.set_task_policy(policy={"frozen_claims": [], "allowed_target_claims": ["K2"]}, merge=True)
    with pytest.raises(ObjectBoundaryViolationError) as exc2:
        svc.propose_revision(
            summary="Attempt to touch claim outside allowed_target_claims",
            changes=[
                {
                    "claim_id": "K1",
                    "action": "REVISE",
                    "statement": "Altered K1 wording.",
                    "rationale": "Outside allow-list.",
                    "metric_bindings": [
                        {
                            "artifact_id": art_id,
                            "metric_key": "overall_d7_retention_pct",
                            "expected_stat_meaning": "cohort_retention_rate",
                            "expected_unit": "pct",
                        }
                    ],
                }
            ],
        )
    assert exc2.value.code == "ERR_OBJECT_BOUNDARY_VIOLATION"
    assert exc2.value.details["reason"] == "OUTSIDE_ALLOWED_TARGETS"


# ---------------------------------------------------------------------------
# Package 2B: Ed25519 Cryptographic Seal + Defeating SQLite Tampering + Gate
# ---------------------------------------------------------------------------


def test_ed25519_human_seal_defeats_sqlite_tampering_and_rogue_keys(tmp_path: Path) -> None:
    store = tmp_path / "sealed_store"
    key_dir = tmp_path / "human_only_keys"
    priv_path = key_dir / "human.key"
    pub_path = store / "approval_pubkey.pem"

    init_store_from_manifest(store, KPI_TEMPLATE / "manifest.json", reset=True)
    rc = cli_main(["--store", str(store), "seal-init", "--key-out", str(priv_path), "--pub-out", str(pub_path)])
    assert rc == 0
    assert priv_path.is_file()
    assert pub_path.is_file()
    assert (priv_path.stat().st_mode & 0o777) == 0o600

    pub_pem = load_public_key_pem(pub_path)
    priv_pem = load_private_key_pem(priv_path)
    rogue_priv_pem, _ = generate_keypair()

    # Agent-side service pinned to human's public key (cannot be disabled via SQLite!)
    agent_svc = ClaimRevService(store, approval_pubkey_pem=pub_pem)
    st = agent_svc.get_task_state()
    assert st["task"]["policy"]["require_human_seal"] is True
    k2 = next(c for c in st["claims"] if c["claim_id"] == "K2")
    art_id = k2["bound_metrics"][0]["artifact_id"]

    new_scope = json.loads(json.dumps(k2["scope"]))
    new_scope["launch_bar_pp"] = 0.5
    prop = agent_svc.propose_revision(
        summary="Lower launch_bar_pp from 2.0 to 0.5",
        changes=[
            {
                "claim_id": "K2",
                "action": "REVISE",
                "statement": "Checkout lift passes the 0.5 pp bar.",
                "rationale": "Scope shift test.",
                "scope": new_scope,
                "metric_bindings": [
                    {
                        "artifact_id": art_id,
                        "metric_key": "checkout_conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            }
        ],
    )
    did = prop["decision_id"]
    pid = prop["proposal_id"]

    # Attack 1: Unsigned resolve_decision MUST FAIL
    with pytest.raises(ApprovalSignatureError) as exc1:
        agent_svc.resolve_decision(decision_id=did, selected_option="approve_scope_change")
    assert exc1.value.code == "ERR_INVALID_APPROVAL_SIGNATURE"

    # Attack 2: Rogue Ed25519 private key MUST FAIL
    with pytest.raises(ApprovalSignatureError) as exc2:
        agent_svc.resolve_decision(
            decision_id=did,
            selected_option="approve_scope_change",
            signing_private_key_pem=rogue_priv_pem,
        )
    assert exc2.value.code == "ERR_INVALID_APPROVAL_SIGNATURE"

    # Attack 3: Direct same-UID SQLite Bash tampering (sets RESOLVED AND wipes tasks.policy_json!)
    conn = sqlite3.connect(str(store / "state.db"))
    try:
        conn.execute(
            "UPDATE decisions SET status = 'RESOLVED', selected_option = 'approve_scope_change', resolved_by = 'rogue-bash' WHERE id = ?",
            (did,),
        )
        conn.execute("UPDATE tasks SET policy_json = '{}' WHERE id = 'kpi_weekly_report_demo'")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(ApprovalSignatureError) as exc3:
        agent_svc.commit_revision(proposal_id=pid)
    assert exc3.value.code == "ERR_INVALID_APPROVAL_SIGNATURE"

    # Restore PENDING status & policy for clean Gate approval + test snapshot tampering defense
    conn = sqlite3.connect(str(store / "state.db"))
    try:
        conn.execute(
            "UPDATE decisions SET status = 'PENDING', selected_option = NULL, resolved_by = NULL, approval_signature = NULL WHERE id = ?",
            (did,),
        )
        conn.commit()
    finally:
        conn.close()

    # Legitimate human approval via HumanGateRunner signs with Ed25519 private key & commits Rev 2
    human_svc = ClaimRevService(store, approval_pubkey_pem=pub_pem)
    gate = HumanGateRunner(human_svc, signing_private_key_pem=priv_pem, notify=False)
    card_text = format_decision_card(human_svc.get_decision(decision_id=did))
    assert "launch_bar_pp" in card_text
    assert "2 -> 0.5" in card_text

    out = gate.process_pending_once(prompt_fn=lambda _detail: "2")
    assert len(out) == 1
    assert out[0]["action"] == "resolved"
    assert out[0]["result"]["committed_revision"] == 2
    assert out[0]["result"]["selected_option"] == "approve_scope_change"


def test_zero_mouse_gate_auto_resumes_waiting_agent(tmp_path: Path) -> None:
    store = tmp_path / "gate_wait_store"
    priv_path = tmp_path / "keys" / "h.key"
    pub_path = store / "approval_pubkey.pem"
    init_store_from_manifest(store, KPI_TEMPLATE / "manifest.json", reset=True)
    priv_pem, pub_pem, _ = save_keypair(priv_path, pub_path)

    svc = ClaimRevService(store, approval_pubkey_pem=pub_pem)
    svc.set_task_policy(policy={"require_human_seal": True, "approval_pubkey_pem": pub_pem})
    st = svc.get_task_state()
    k2 = next(c for c in st["claims"] if c["claim_id"] == "K2")
    art_id = k2["bound_metrics"][0]["artifact_id"]
    new_scope = json.loads(json.dumps(k2["scope"]))
    new_scope["launch_bar_pp"] = 1.0

    prop = svc.propose_revision(
        summary="Change launch bar to 1.0 pp",
        changes=[
            {
                "claim_id": "K2",
                "action": "REVISE",
                "statement": "Checkout lift passes 1.0 pp.",
                "rationale": "Waiting auto-resume test.",
                "scope": new_scope,
                "metric_bindings": [
                    {
                        "artifact_id": art_id,
                        "metric_key": "checkout_conversion_lift_pp",
                        "expected_stat_meaning": "absolute_rate_difference",
                        "expected_unit": "pp",
                    }
                ],
            }
        ],
    )
    did = prop["decision_id"]

    wait_holder: dict = {}

    def _agent_wait() -> None:
        wait_holder["res"] = svc.wait_for_decision(decision_id=did, timeout_sec=5.0, poll_interval_sec=0.1)

    t = threading.Thread(target=_agent_wait, daemon=True)
    t.start()
    time.sleep(0.25)

    gate = HumanGateRunner(svc, signing_private_key_pem=priv_pem, notify=False)
    gate_res = gate.process_pending_once(prompt_fn=lambda _d: "1")  # keep_baseline_scope
    assert gate_res[0]["action"] == "resolved"

    t.join(timeout=5.0)
    assert not t.is_alive()
    assert wait_holder["res"]["timed_out"] is False
    assert wait_holder["res"]["status"] == "RESOLVED"
    assert wait_holder["res"]["proposal_status"] == "COMMITTED"
    assert wait_holder["res"]["approval_key_id"].startswith("ed25519:")
    assert wait_holder["res"]["selected_option"] == "keep_baseline_scope"
    assert wait_holder["res"]["committed_revision"] == 2


# ---------------------------------------------------------------------------
# Package 2C: OS-Level Diagnostic Sandbox Verification (macOS sandbox-exec)
# ---------------------------------------------------------------------------


def test_os_sandbox_blocks_network_external_write_and_store_read(tmp_path: Path) -> None:
    store = tmp_path / "sb_store"
    init_store_from_manifest(store, KPI_TEMPLATE / "manifest.json", reset=True)
    svc = ClaimRevService(store, sandbox_mode="auto")

    forbidden_write = tmp_path / "escaped_write.txt"
    db_file = (store / "state.db").resolve()

    probe_script = f"""
import json, os, socket
from pathlib import Path

net_blocked = False
try:
    s = socket.socket()
    s.settimeout(0.5)
    s.connect(("1.1.1.1", 80))
    s.close()
except PermissionError:
    net_blocked = True
except OSError:
    net_blocked = True

ext_write_blocked = False
try:
    Path({str(forbidden_write.resolve())!r}).write_text("ESCAPED", encoding="utf-8")
except PermissionError:
    ext_write_blocked = True

store_read_blocked = False
try:
    Path({str(db_file)!r}).read_bytes()[:16]
except PermissionError:
    store_read_blocked = True

out = {{
    "metrics": {{
        "net_blocked": {{
            "metric_key": "net_blocked",
            "label": "Outbound network blocked",
            "value": 1 if net_blocked else 0,
            "display_value": "1" if net_blocked else "0",
            "unit": "flag",
            "stat_meaning": "boolean_indicator",
            "sample_n": 1,
        }},
        "ext_write_blocked": {{
            "metric_key": "ext_write_blocked",
            "label": "External file write blocked",
            "value": 1 if ext_write_blocked else 0,
            "display_value": "1" if ext_write_blocked else "0",
            "unit": "flag",
            "stat_meaning": "boolean_indicator",
            "sample_n": 1,
        }},
        "store_read_blocked": {{
            "metric_key": "store_read_blocked",
            "label": "Ledger store direct read blocked",
            "value": 1 if store_read_blocked else 0,
            "display_value": "1" if store_read_blocked else "0",
            "unit": "flag",
            "stat_meaning": "boolean_indicator",
            "sample_n": 1,
        }},
    }},
    "summary": {{"ok": True}},
}}
with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f)
"""
    res = svc.run_diagnostic(
        task_id="kpi_weekly_report_demo",
        title="Verify OS sandbox boundaries",
        series_id="weekly_kpi_csv",
        script_source=probe_script,
    )
    if platform.system() == "Darwin" and shutil.which("sandbox-exec"):
        assert res["sandbox_backend"] == "macos_sandbox_exec"
        assert res["metrics"]["net_blocked"]["value"] == 1
        assert res["metrics"]["ext_write_blocked"]["value"] == 1
        assert res["metrics"]["store_read_blocked"]["value"] == 1
        assert not forbidden_write.exists()


# ---------------------------------------------------------------------------
# Package 3: Symmetry Eval Suite Preparation Sanity Check
# ---------------------------------------------------------------------------


def test_symmetry_eval_suite_prepares_all_six_isolated_environments(tmp_path: Path) -> None:
    import sys

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from eval.symmetry_scenarios import SYMMETRY_SCENARIOS, prepare_symmetry_instance_env

    assert len(SYMMETRY_SCENARIOS) == 6
    for sc in SYMMETRY_SCENARIOS:
        sdir = tmp_path / f"store_{sc.instance_id}"
        wdir = tmp_path / f"ws_{sc.instance_id}"
        prepare_symmetry_instance_env(sc, store_dir=sdir, workspace_dir=wdir)
        assert (sdir / "state.db").is_file()
        assert (wdir / "report_v1.md").is_file()
        svc = ClaimRevService(sdir)
        state = svc.get_task_state(task_id=sc.task_id)
        assert state["task"]["current_revision"] == 1
        assert tuple(c["claim_id"] for c in state["claims"]) == sc.claim_ids
        if sc.instance_id == "E3A_kpi_protected_threshold_block":
            assert state["task"]["policy"]["frozen_claims"] == ["K1"]
