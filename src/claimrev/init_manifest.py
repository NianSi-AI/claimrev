"""Zero-plugin declarative manifest initializer (`claimrev init --spec manifest.json`).

Enables any researcher or analyst to bootstrap a Revision-1 ledger from plain data files
(CSV/JSON/TSV) + optional baseline verification scripts or typed inline metrics —
without writing a domain-specific Python plugin module.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .computations import ComputationRegistry
from .errors import ValidationError
from .service import ClaimRevService


def _resolve_manifest_path(base_dir: Path, raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = (base_dir / p).resolve()
    return p


def init_store_from_manifest(
    store_dir: str | Path,
    manifest_path: str | Path,
    *,
    reset: bool = False,
    registry: ComputationRegistry | None = None,
) -> dict[str, Any]:
    """Bootstrap a claimrev store (Revision 1) from a portable JSON manifest."""
    mpath = Path(manifest_path).expanduser().resolve()
    if not mpath.is_file():
        raise ValidationError(f"Manifest file not found: {mpath}")
    try:
        spec = json.loads(mpath.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Manifest is not valid JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise ValidationError("Manifest root must be a JSON object")

    base_dir = mpath.parent
    sdir = Path(store_dir).expanduser().resolve()
    if reset and sdir.exists():
        shutil.rmtree(sdir)

    title = str(spec.get("title", "")).strip()
    if not title:
        raise ValidationError("Manifest requires a non-empty 'title'")
    task_id = str(spec.get("task_id", "")).strip() or None
    description = str(spec.get("description", "")).strip()
    policy = spec.get("policy")
    shared_params = spec.get("shared_params")

    svc = ClaimRevService(sdir, registry=registry)
    task = svc.create_task(
        task_id=task_id,
        title=title,
        description=description,
        policy=policy,
        shared_params=shared_params,
    )
    tid = task["task_id"]

    # 1. Ingest declared data series batches
    ingested_series: dict[str, dict[str, Any]] = {}
    for idx, ds in enumerate(spec.get("data_series", [])):
        if not isinstance(ds, dict):
            raise ValidationError(f"data_series[{idx}] must be an object")
        sid = str(ds.get("series_id", "")).strip()
        raw_file = str(ds.get("file", "")).strip()
        if not sid or not raw_file:
            raise ValidationError(f"data_series[{idx}] requires 'series_id' and 'file'")
        fpath = _resolve_manifest_path(base_dir, raw_file)
        res = svc.ingest_data_batch(
            task_id=tid,
            series_id=sid,
            file_path=fpath,
            vintage_tag=ds.get("vintage_tag"),
            release_key=ds.get("release_key"),
            description=str(ds.get("description", "")),
        )
        ingested_series[sid] = res

    # 2. Run baseline diagnostics (zero-plugin verification scripts) or import inline typed metrics
    artifact_aliases: dict[str, str] = {}
    for idx, diag in enumerate(spec.get("baseline_diagnostics", [])):
        if not isinstance(diag, dict):
            raise ValidationError(f"baseline_diagnostics[{idx}] must be an object")
        alias = str(diag.get("id", "")).strip()
        if not alias:
            raise ValidationError(f"baseline_diagnostics[{idx}] requires 'id'")
        if alias in artifact_aliases:
            raise ValidationError(f"Duplicate baseline artifact id {alias!r}")
        script_source = diag.get("script_source")
        script_file = diag.get("script_file")
        if script_file and not script_source:
            spath = _resolve_manifest_path(base_dir, str(script_file))
            if not spath.is_file():
                raise ValidationError(f"baseline_diagnostics[{idx}] script_file not found: {spath}")
            script_source = spath.read_text(encoding="utf-8")
        if not script_source:
            raise ValidationError(f"baseline_diagnostics[{idx}] requires 'script_file' or 'script_source'")
        dres = svc.run_diagnostic(
            task_id=tid,
            title=str(diag.get("title") or f"Baseline diagnostic: {alias}"),
            script_source=str(script_source),
            series_id=diag.get("series_id"),
            timeout_sec=int(diag.get("timeout_sec", 30)),
        )
        artifact_aliases[alias] = dres["artifact_id"]

    for idx, mblk in enumerate(spec.get("inline_metrics", [])):
        if not isinstance(mblk, dict):
            raise ValidationError(f"inline_metrics[{idx}] must be an object")
        alias = str(mblk.get("id", "")).strip()
        metrics_map = mblk.get("metrics")
        if not alias or not isinstance(metrics_map, dict) or not metrics_map:
            raise ValidationError(f"inline_metrics[{idx}] requires 'id' and non-empty 'metrics' dict")
        if alias in artifact_aliases:
            raise ValidationError(f"Duplicate baseline artifact id {alias!r}")
        mres = svc.import_baseline_metrics(
            task_id=tid,
            title=str(mblk.get("title") or f"Imported baseline metrics: {alias}"),
            metrics=metrics_map,
            series_id=mblk.get("series_id"),
            summary=mblk.get("summary") if isinstance(mblk.get("summary"), dict) else None,
        )
        artifact_aliases[alias] = mres["artifact_id"]

    # 3. Resolve metric bindings & import initial Revision-1 claims
    raw_claims = spec.get("claims", [])
    if not isinstance(raw_claims, list) or not raw_claims:
        raise ValidationError("Manifest requires a non-empty 'claims' list")

    resolved_claims: list[dict[str, Any]] = []
    for idx, c in enumerate(raw_claims):
        if not isinstance(c, dict):
            raise ValidationError(f"claims[{idx}] must be an object")
        c_copy = dict(c)
        bindings = []
        for b_idx, b in enumerate(c.get("metric_bindings", [])):
            if not isinstance(b, dict):
                raise ValidationError(f"claims[{idx}].metric_bindings[{b_idx}] must be an object")
            b_copy = dict(b)
            if not b_copy.get("artifact_id"):
                ref_id = b_copy.pop("diagnostic_id", None) or b_copy.pop("metrics_id", None)
                if not ref_id or ref_id not in artifact_aliases:
                    raise ValidationError(
                        f"claims[{idx}].metric_bindings[{b_idx}] references unknown baseline id {ref_id!r}",
                        details={"available_ids": sorted(artifact_aliases.keys())},
                    )
                b_copy["artifact_id"] = artifact_aliases[ref_id]
            else:
                b_copy.pop("diagnostic_id", None)
                b_copy.pop("metrics_id", None)
            bindings.append(b_copy)
        c_copy["metric_bindings"] = bindings

        links = []
        for l_idx, lk in enumerate(c.get("evidence_links", [])):
            if not isinstance(lk, dict):
                raise ValidationError(f"claims[{idx}].evidence_links[{l_idx}] must be an object")
            lk_copy = dict(lk)
            if not lk_copy.get("artifact_id"):
                ref_id = lk_copy.pop("diagnostic_id", None) or lk_copy.pop("metrics_id", None)
                if not ref_id or ref_id not in artifact_aliases:
                    raise ValidationError(
                        f"claims[{idx}].evidence_links[{l_idx}] references unknown baseline id {ref_id!r}",
                        details={"available_ids": sorted(artifact_aliases.keys())},
                    )
                lk_copy["artifact_id"] = artifact_aliases[ref_id]
            else:
                lk_copy.pop("diagnostic_id", None)
                lk_copy.pop("metrics_id", None)
            links.append(lk_copy)
        c_copy["evidence_links"] = links
        resolved_claims.append(c_copy)

    summary = str(spec.get("initial_summary") or f"Initial manifest import: {title}")
    imported = svc.import_initial_claims(task_id=tid, summary=summary, claims=resolved_claims)
    return {
        "task_id": tid,
        "title": title,
        "revision": imported["revision"],
        "data_series": sorted(ingested_series.keys()),
        "baseline_artifacts": artifact_aliases,
        "claims": imported["claims"],
        "policy": svc.get_task_policy(task_id=tid),
        "exports": imported["exports"],
    }
