"""Human CLI for claimrev: init manifests, manage object policies, seal & approve decisions,
run the resident zero-mouse `gate` daemon, recover exports, and ingest data batches.

Human decision resolution (`approve`, `approve-web`, `gate`, `policy`, `seal-init`) is
intentionally exposed ONLY through this out-of-band CLI and NEVER registered as an MCP tool.
When paired with `claimrev seal-init` (Ed25519 asymmetric signing), even same-account SQLite
tampering cannot forge an approved decision without the human's out-of-band private key.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .computations import ComputationRegistry
from .errors import ClaimRevError
from .gate import HumanGateRunner
from .init_manifest import init_store_from_manifest
from .service import ClaimRevService
from .signing import load_private_key_pem, save_keypair


def _load_registry(plugins: list[str] | None = None) -> ComputationRegistry:
    reg = ComputationRegistry()
    specs = list(plugins or [])
    env_plugins = os.environ.get("CLAIMREV_PLUGINS", "").strip()
    if env_plugins:
        for item in env_plugins.split(","):
            item = item.strip()
            if item and item not in specs:
                specs.append(item)
    for spec in specs:
        reg.load_plugin_spec(spec)
    return reg


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="claimrev", description="claimrev ledger, object-policy & human approval CLI")
    p.add_argument(
        "--store",
        default=os.environ.get("CLAIMREV_STORE", str(Path.home() / ".claimrev" / "default")),
        help="Path to claimrev store directory (or set CLAIMREV_STORE)",
    )
    p.add_argument(
        "--plugin",
        action="append",
        default=[],
        help="Computation plugin import spec (module:register). Can also set CLAIMREV_PLUGINS.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # init (Zero-plugin declarative manifest initializer!)
    p_init = sub.add_parser("init", help="Bootstrap a claimrev store from a zero-plugin JSON manifest")
    p_init.add_argument("--spec", required=True, help="Path to manifest JSON file")
    p_init.add_argument("--reset", action="store_true", help="Remove existing store directory before initializing")

    # status
    p_status = sub.add_parser("status", help="Show task state, policy, claims, data series, and pending decisions")
    p_status.add_argument("--task-id", default=None)
    p_status.add_argument("--all-statuses", action="store_true")

    # decisions
    p_dec = sub.add_parser("decisions", help="List pending human decisions")
    p_dec.add_argument("--task-id", default=None)

    # policy (Human-only object-boundary & autonomous-scope configuration)
    p_pol = sub.add_parser("policy", help="Inspect or update explicit object-boundary task policy (human CLI only)")
    p_pol.add_argument("--task-id", default=None)
    p_pol.add_argument("--freeze", action="append", default=None, help="Mark claim_id as frozen/read-only (repeatable)")
    p_pol.add_argument(
        "--allow-target",
        action="append",
        default=None,
        help="Explicit allow-list of claim_ids agent may mutate (repeatable)",
    )
    p_pol.add_argument(
        "--clear-allowed-targets",
        action="store_true",
        help="Remove explicit allowed_target_claims allow-list restriction",
    )
    p_pol.add_argument(
        "--mutable-scope",
        action="append",
        default=None,
        help="Dotted scope key or 'prefix.*' pattern the agent may update autonomously (repeatable)",
    )
    p_pol.add_argument(
        "--enforce-downstream-review",
        choices=("true", "false"),
        default=None,
        help="Require reviewing all active downstream depends_on_claims when an upstream claim mutates",
    )
    p_pol.add_argument(
        "--replace",
        action="store_true",
        help="Replace entire policy instead of merging with existing policy",
    )

    # seal-init (Generate out-of-band Ed25519 keypair & enable cryptographic human approval sealing)
    p_seal = sub.add_parser(
        "seal-init",
        help="Generate Ed25519 human-approval keypair and require cryptographic approval seals on this task",
    )
    p_seal.add_argument("--task-id", default=None)
    p_seal.add_argument(
        "--key-out",
        default=str(Path.home() / ".claimrev-keys" / "human_approval.key"),
        help="Path to save the human-only Ed25519 private key (0600, keep OUTSIDE agent workspace/store)",
    )
    p_seal.add_argument(
        "--pub-out",
        default=None,
        help="Optional path to save the Ed25519 public key PEM (defaults to <store>/approval_pubkey.pem)",
    )

    # gate (Zero-mouse resident keyboard approval daemon)
    p_gate = sub.add_parser(
        "gate",
        help="Run zero-mouse out-of-band human approval gate (desktop notifications + 1-keystroke approve)",
    )
    p_gate.add_argument("--task-id", default=None)
    p_gate.add_argument("--key", default=None, help="Path to human Ed25519 private key PEM (for sealed stores)")
    p_gate.add_argument("--no-notify", action="store_true", help="Disable native desktop notifications")
    p_gate.add_argument("--poll", type=float, default=0.5, help="Poll interval in seconds (default: 0.5)")
    p_gate.add_argument("--once", action="store_true", help="Process currently pending decisions once and exit")

    # approve (Human-only out-of-band CLI approval channel)
    p_app = sub.add_parser("approve", help="Approve a pending human decision card (human CLI only)")
    p_app.add_argument("--decision-id", required=True)
    p_app.add_argument("--option", required=True, help="Exact option_id from the decision card")
    p_app.add_argument("--key", default=None, help="Path to human Ed25519 private key PEM (required if sealed)")
    p_app.add_argument("--idempotency-key", default=None)
    p_app.add_argument("--resolved-by", default="human-cli")
    p_app.add_argument(
        "--resolve-only",
        action="store_true",
        help="Only mark decision RESOLVED without immediately committing the proposal",
    )

    # approve-web (Thin local browser Human Decision Surface on 127.0.0.1 with one-time token)
    p_web = sub.add_parser("approve-web", help="Launch local browser approval card (127.0.0.1 + one-time token)")
    p_web.add_argument("--decision-id", default=None, help="Specific decision_id to open (defaults to latest pending)")
    p_web.add_argument("--key", default=None, help="Path to human Ed25519 private key PEM (required if sealed)")
    p_web.add_argument("--port", type=int, default=0, help="Local port (0 = automatic ephemeral port)")
    p_web.add_argument("--no-open", action="store_true", help="Do not auto-open the system browser")

    # commit
    p_com = sub.add_parser("commit", help="Commit a READY or RESOLVED proposal")
    p_com.add_argument("--proposal-id", required=True)
    p_com.add_argument("--task-id", default=None)

    # audit-pack (Zero-history, code-blind cross-section audit bundle exporter)
    p_ap = sub.add_parser(
        "audit-pack",
        help="Export a clean-slate, zero-history cross-section audit bundle for a fresh independent reviewer",
    )
    p_ap.add_argument("--task-id", default=None)
    p_ap.add_argument(
        "--manuscript",
        default=None,
        help="Optional rendered manuscript/report file (.md/.txt) to attach alongside active claims",
    )
    p_ap.add_argument(
        "--include-code-ids",
        action="store_true",
        help="Include internal metric_key variable names (default hides them for code-blind auditing)",
    )
    p_ap.add_argument(
        "--out",
        default=None,
        help="Write Markdown bundle to file and print JSON metadata (default prints Markdown to stdout)",
    )

    # recover
    p_rec = sub.add_parser("recover", help="Rebuild missing/interrupted report exports from SQLite + archive")
    p_rec.add_argument("--task-id", default=None)

    # ingest-batch
    p_batch = sub.add_parser("ingest-batch", help="Ingest a new data batch for an existing series")
    p_batch.add_argument("--task-id", default=None)
    p_batch.add_argument("--series-id", required=True)
    p_batch.add_argument("--file", required=True)
    p_batch.add_argument("--vintage-tag", default=None)
    p_batch.add_argument("--release-key", default=None)

    # seed-module (generic loader hook so core does not import examples statically)
    p_seed = sub.add_parser("seed-module", help="Run a seed function spec (e.g. pkg.seed:seed_initial_report)")
    p_seed.add_argument("--spec", required=True, help="module:callable accepting store_dir")
    p_seed.add_argument("--reset", action="store_true", help="Remove existing store directory before seeding")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store_dir = Path(args.store).expanduser().resolve()

    try:
        if args.cmd == "init":
            reg = _load_registry(args.plugin)
            res = init_store_from_manifest(store_dir, args.spec, reset=args.reset, registry=reg)
            _print_json(res)
            return 0

        if args.cmd == "seed-module":
            if args.reset and store_dir.exists():
                import shutil

                shutil.rmtree(store_dir)
            import importlib

            mod_name, fn_name = args.spec.split(":", 1)
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, fn_name)
            res = fn(store_dir)
            _print_json(res)
            return 0

        reg = _load_registry(args.plugin)
        svc = ClaimRevService(store_dir, registry=reg)

        if args.cmd == "status":
            res = svc.get_task_state(task_id=args.task_id, include_all_statuses=args.all_statuses)
            _print_json(res)
        elif args.cmd == "decisions":
            state = svc.get_task_state(task_id=args.task_id)
            _print_json(state["pending_decisions"])
        elif args.cmd == "policy":
            updates: dict[str, Any] = {}
            if args.freeze is not None:
                updates["frozen_claims"] = args.freeze
            if args.allow_target is not None:
                updates["allowed_target_claims"] = args.allow_target
            if args.clear_allowed_targets:
                updates["allowed_target_claims"] = None
            if args.mutable_scope is not None:
                updates["mutable_scope_keys"] = args.mutable_scope
            if args.enforce_downstream_review is not None:
                updates["enforce_downstream_review"] = args.enforce_downstream_review == "true"
            if updates or args.replace:
                res = svc.set_task_policy(task_id=args.task_id, policy=updates, merge=not args.replace)
            else:
                res = {"policy": svc.get_task_policy(task_id=args.task_id)}
            _print_json(res)
        elif args.cmd == "seal-init":
            priv_path = Path(args.key_out).expanduser().resolve()
            pub_path = (
                Path(args.pub_out).expanduser().resolve()
                if args.pub_out
                else (store_dir / "approval_pubkey.pem")
            )
            _, pub_pem, key_id = save_keypair(priv_path, pub_path)
            updated = svc.set_task_policy(
                task_id=args.task_id,
                policy={"require_human_seal": True, "approval_pubkey_pem": pub_pem},
                merge=True,
            )
            _print_json(
                {
                    "task_id": updated["task_id"],
                    "key_id": key_id,
                    "private_key_path": str(priv_path),
                    "public_key_path": str(pub_path),
                    "pin_env_for_mcp": f"CLAIMREV_APPROVAL_PUBKEY_PATH={pub_path}",
                    "gate_command": f"claimrev --store {store_dir} gate --key {priv_path}",
                }
            )
        elif args.cmd == "gate":
            priv_pem = load_private_key_pem(args.key) if args.key else None
            runner = HumanGateRunner(svc, signing_private_key_pem=priv_pem, notify=not args.no_notify)
            return runner.run_forever(task_id=args.task_id, poll_interval_sec=args.poll, once=args.once)
        elif args.cmd == "approve":
            priv_pem = load_private_key_pem(args.key) if args.key else None
            res = svc.resolve_decision(
                decision_id=args.decision_id,
                selected_option=args.option,
                idempotency_key=args.idempotency_key,
                resolved_by=args.resolved_by,
                auto_commit=not args.resolve_only,
                signing_private_key_pem=priv_pem,
            )
            _print_json(res)
        elif args.cmd == "approve-web":
            import webbrowser
            from .approval_ui import create_approval_server

            priv_pem = load_private_key_pem(args.key) if args.key else None
            server, url, _ = create_approval_server(
                svc,
                decision_id=args.decision_id,
                port=args.port,
                signing_private_key_pem=priv_pem,
            )
            print(f"Human Decision Surface 已启动：{url}", flush=True)
            print("按 Ctrl+C 退出本地审批服务。", flush=True)
            if not args.no_open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
        elif args.cmd == "commit":
            res = svc.commit_revision(proposal_id=args.proposal_id, task_id=args.task_id)
            _print_json(res)
        elif args.cmd == "audit-pack":
            res = svc.export_audit_pack(
                task_id=args.task_id,
                manuscript_path=args.manuscript,
                include_code_identifiers=args.include_code_ids,
                output_path=args.out,
            )
            if args.out:
                meta = {k: v for k, v in res.items() if k != "markdown"}
                _print_json(meta)
            else:
                print(res["markdown"], end="")
        elif args.cmd == "recover":
            res = svc.recover_exports(task_id=args.task_id)
            _print_json(res)
        elif args.cmd == "ingest-batch":
            res = svc.ingest_data_batch(
                task_id=args.task_id,
                series_id=args.series_id,
                file_path=args.file,
                vintage_tag=args.vintage_tag,
                release_key=args.release_key,
            )
            _print_json(res)
        return 0
    except ClaimRevError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
