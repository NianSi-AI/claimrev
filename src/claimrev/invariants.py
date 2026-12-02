"""Declarative cross-section invariants and comparison-basis compatibility guards.

Pure, white-box, domain-agnostic checks (zero `eval()`, zero prose regexes):
- `validate_comparison_groups`: blocks apples-to-oranges metric comparisons within a
  `comparison_group` (e.g. comparing an intrinsic noiseless model prediction against a
  measurement-noisy observed statistic, or mismatched units).
- `validate_claim_invariants`: verifies declarative metric/scope/envelope assertions
  (e.g. conditional detection floors or summary bound-envelope monotonicity so a summary
  inequality can never round down below an underlying metric).
"""

from __future__ import annotations

from typing import Any

from .errors import IncompatibleComparisonError, InvariantViolationError, ValidationError

VALID_CLAIM_ROLES = {"detail", "summary"}
VALID_INVARIANT_OPS = {"gte", "gt", "lte", "lt", "eq", "ne", "between", "in_set"}


def normalize_claim_role(raw: Any) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return "detail"
    role = str(raw).strip().lower()
    if role not in VALID_CLAIM_ROLES:
        raise ValidationError(
            f"Invalid claim_role {raw!r}; expected one of {sorted(VALID_CLAIM_ROLES)}",
            details={"claim_role": raw, "valid_claim_roles": sorted(VALID_CLAIM_ROLES)},
        )
    return role


def normalize_shared_params(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise ValidationError("shared_params must be a list of non-empty strings")
    return sorted({x.strip() for x in raw})


def normalize_task_shared_params(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("task shared_params must be a JSON object")
    out: dict[str, Any] = {}
    for k, v in sorted(raw.items(), key=lambda kv: str(kv[0]).strip()):
        ks = str(k).strip()
        if not ks:
            raise ValidationError("task shared_params keys must be non-empty strings")
        out[ks] = v
    return out


def normalize_invariants(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValidationError("invariants must be a list of invariant objects")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValidationError(f"invariants[{idx}] must be an object")
        op = str(item.get("op", "")).strip().lower()
        if op not in VALID_INVARIANT_OPS:
            raise ValidationError(
                f"invariants[{idx}] has invalid op {item.get('op')!r}",
                details={"index": idx, "valid_ops": sorted(VALID_INVARIANT_OPS)},
            )
        if "lhs" not in item or "rhs" not in item:
            raise ValidationError(
                f"invariants[{idx}] requires 'lhs', 'op', and 'rhs'",
                details={"index": idx},
            )
        tol = item.get("tolerance", 0.0)
        if isinstance(tol, bool) or not isinstance(tol, (int, float)) or float(tol) < 0:
            raise ValidationError(f"invariants[{idx}].tolerance must be a non-negative number")

        norm: dict[str, Any] = {
            "name": str(item.get("name") or f"invariant_{idx + 1}").strip(),
            "lhs": item["lhs"],
            "op": op,
            "rhs": item["rhs"],
        }
        if item.get("message"):
            norm["message"] = str(item["message"]).strip()
        if float(tol) > 0:
            norm["tolerance"] = float(tol)
        if item.get("metric_keys") is not None:
            mkeys = item["metric_keys"]
            if not isinstance(mkeys, list) or not all(isinstance(x, str) and x.strip() for x in mkeys):
                raise ValidationError(f"invariants[{idx}].metric_keys must be a list of non-empty strings")
            norm["metric_keys"] = sorted({x.strip() for x in mkeys})
        if item.get("metric_role") is not None:
            mrole = str(item["metric_role"]).strip()
            if not mrole:
                raise ValidationError(f"invariants[{idx}].metric_role must be non-empty when set")
            norm["metric_role"] = mrole
        if op == "between":
            rhs = item["rhs"]
            if not isinstance(rhs, list) or len(rhs) != 2:
                raise ValidationError(f"invariants[{idx}] with op='between' requires rhs=[low, high]")
        if op == "in_set":
            rhs = item["rhs"]
            if not (isinstance(rhs, list) or (isinstance(rhs, str) and rhs.startswith("scope."))):
                raise ValidationError(
                    f"invariants[{idx}] with op='in_set' requires rhs to be a list or 'scope.<path>'"
                )
        out.append(norm)
    return out


def validate_comparison_groups(claim_id: str, resolved_metrics: list[dict[str, Any]]) -> None:
    """Reject apples-to-oranges metric comparisons within the same comparison_group."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for rec in resolved_metrics:
        grp = str(rec.get("comparison_group") or "").strip()
        if grp:
            groups.setdefault(grp, []).append(rec)

    for grp, members in sorted(groups.items()):
        if len(members) < 2:
            continue

        units = {str(m.get("unit", "")) for m in members}
        if len(units) > 1:
            raise IncompatibleComparisonError(
                f"Claim {claim_id!r} comparison_group {grp!r} mixes incompatible units {sorted(units)}",
                details={
                    "claim_id": claim_id,
                    "comparison_group": grp,
                    "reason": "UNIT_MISMATCH",
                    "members": [
                        {
                            "metric_key": m.get("metric_key"),
                            "display_value": m.get("display_value"),
                            "unit": m.get("unit"),
                            "basis": m.get("basis"),
                        }
                        for m in members
                    ],
                },
            )

        bases = {
            (str(m["basis"]).strip() if m.get("basis") is not None and str(m["basis"]).strip() else None)
            for m in members
        }
        has_any_basis = any(b is not None for b in bases)
        if has_any_basis and len(bases) > 1:
            readable_bases = sorted(b if b is not None else "<unspecified>" for b in bases)
            raise IncompatibleComparisonError(
                f"Claim {claim_id!r} comparison_group {grp!r} mixes incompatible comparison bases "
                f"{readable_bases}; metrics in the same comparison group must share an identical basis.",
                details={
                    "claim_id": claim_id,
                    "comparison_group": grp,
                    "reason": "BASIS_MISMATCH",
                    "bases": readable_bases,
                    "members": [
                        {
                            "metric_key": m.get("metric_key"),
                            "display_value": m.get("display_value"),
                            "unit": m.get("unit"),
                            "stat_meaning": m.get("stat_meaning"),
                            "basis": m.get("basis"),
                        }
                        for m in members
                    ],
                },
            )


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _extract_numeric_values(val: Any) -> list[float]:
    if _is_number(val):
        return [float(val)]
    if isinstance(val, (list, tuple)):
        nums: list[float] = []
        for item in val:
            if _is_number(item):
                nums.append(float(item))
        return nums
    return []


def _resolve_dotted_path(obj: dict[str, Any], dotted_path: str) -> tuple[bool, Any]:
    cur: Any = obj
    for part in dotted_path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _resolve_operand(
    spec: Any,
    *,
    inv: dict[str, Any],
    claim_id: str,
    inv_name: str,
    metrics_by_key: dict[str, dict[str, Any]],
    resolved_metrics: list[dict[str, Any]],
    scope: dict[str, Any],
) -> Any:
    if not isinstance(spec, str):
        return spec

    if spec in {"max_bound_metric", "min_bound_metric"}:
        allowed_keys = set(inv["metric_keys"]) if inv.get("metric_keys") else None
        allowed_role = inv.get("metric_role")
        nums: list[float] = []
        for rec in resolved_metrics:
            if allowed_keys is not None and rec.get("metric_key") not in allowed_keys:
                continue
            if allowed_role is not None and rec.get("role") != allowed_role:
                continue
            nums.extend(_extract_numeric_values(rec.get("value")))
        if not nums:
            raise InvariantViolationError(
                f"Claim {claim_id!r} invariant {inv_name!r} could not evaluate {spec!r}: no numeric bound metrics matched",
                details={"claim_id": claim_id, "invariant": inv_name, "operand": spec, "reason": "NO_NUMERIC_METRICS"},
            )
        return max(nums) if spec == "max_bound_metric" else min(nums)

    if spec.startswith("metric."):
        tail = spec[len("metric.") :]
        if tail in metrics_by_key:
            return metrics_by_key[tail].get("value")
        if tail.endswith(".min") or tail.endswith(".max"):
            mkey, agg = tail.rsplit(".", 1)
            if mkey in metrics_by_key:
                nums = _extract_numeric_values(metrics_by_key[mkey].get("value"))
                if not nums:
                    raise InvariantViolationError(
                        f"Claim {claim_id!r} invariant {inv_name!r}: metric {mkey!r} has no numeric values",
                        details={"claim_id": claim_id, "invariant": inv_name, "metric_key": mkey, "reason": "NON_NUMERIC_METRIC"},
                    )
                return min(nums) if agg == "min" else max(nums)
        raise InvariantViolationError(
            f"Claim {claim_id!r} invariant {inv_name!r} references missing bound metric {tail!r}",
            details={
                "claim_id": claim_id,
                "invariant": inv_name,
                "operand": spec,
                "available_metric_keys": sorted(metrics_by_key.keys()),
                "reason": "MISSING_METRIC",
            },
        )

    if spec.startswith("scope."):
        path = spec[len("scope.") :]
        found, val = _resolve_dotted_path(scope, path)
        if not found:
            raise InvariantViolationError(
                f"Claim {claim_id!r} invariant {inv_name!r} references missing scope key {path!r}",
                details={"claim_id": claim_id, "invariant": inv_name, "operand": spec, "reason": "MISSING_SCOPE_KEY"},
            )
        return val

    return spec


def validate_claim_invariants(
    claim_id: str,
    invariants: list[dict[str, Any]],
    resolved_metrics: list[dict[str, Any]],
    scope: dict[str, Any],
) -> None:
    """Evaluate declarative metric/scope/envelope invariants on a claim; fail-closed on violation."""
    if not invariants:
        return

    metrics_by_key: dict[str, dict[str, Any]] = {}
    for rec in resolved_metrics:
        mkey = str(rec.get("metric_key", "")).strip()
        if mkey:
            metrics_by_key[mkey] = rec

    for inv in invariants:
        inv_name = str(inv.get("name", "invariant"))
        op = str(inv["op"])
        tol = float(inv.get("tolerance", 0.0))
        lhs_val = _resolve_operand(
            inv["lhs"],
            inv=inv,
            claim_id=claim_id,
            inv_name=inv_name,
            metrics_by_key=metrics_by_key,
            resolved_metrics=resolved_metrics,
            scope=scope,
        )

        if op == "between":
            lo_val = _resolve_operand(
                inv["rhs"][0],
                inv=inv,
                claim_id=claim_id,
                inv_name=inv_name,
                metrics_by_key=metrics_by_key,
                resolved_metrics=resolved_metrics,
                scope=scope,
            )
            hi_val = _resolve_operand(
                inv["rhs"][1],
                inv=inv,
                claim_id=claim_id,
                inv_name=inv_name,
                metrics_by_key=metrics_by_key,
                resolved_metrics=resolved_metrics,
                scope=scope,
            )
            if not (_is_number(lhs_val) and _is_number(lo_val) and _is_number(hi_val)):
                raise InvariantViolationError(
                    f"Claim {claim_id!r} invariant {inv_name!r} requires numeric operands for 'between'",
                    details={"claim_id": claim_id, "invariant": inv_name, "lhs": lhs_val, "rhs": [lo_val, hi_val]},
                )
            passed = (float(lo_val) - tol) <= float(lhs_val) <= (float(hi_val) + tol)
            rhs_val: Any = [lo_val, hi_val]
        else:
            rhs_val = _resolve_operand(
                inv["rhs"],
                inv=inv,
                claim_id=claim_id,
                inv_name=inv_name,
                metrics_by_key=metrics_by_key,
                resolved_metrics=resolved_metrics,
                scope=scope,
            )
            if op in {"gte", "gt", "lte", "lt"}:
                if not (_is_number(lhs_val) and _is_number(rhs_val)):
                    raise InvariantViolationError(
                        f"Claim {claim_id!r} invariant {inv_name!r} requires numeric operands for {op!r}",
                        details={"claim_id": claim_id, "invariant": inv_name, "lhs": lhs_val, "op": op, "rhs": rhs_val},
                    )
                lf, rf = float(lhs_val), float(rhs_val)
                if op == "gte":
                    passed = lf >= (rf - tol)
                elif op == "gt":
                    passed = lf > rf
                elif op == "lte":
                    passed = lf <= (rf + tol)
                else:  # lt
                    passed = lf < rf
            elif op == "eq":
                if _is_number(lhs_val) and _is_number(rhs_val) and tol > 0:
                    passed = abs(float(lhs_val) - float(rhs_val)) <= tol
                else:
                    passed = lhs_val == rhs_val
            elif op == "ne":
                if _is_number(lhs_val) and _is_number(rhs_val) and tol > 0:
                    passed = abs(float(lhs_val) - float(rhs_val)) > tol
                else:
                    passed = lhs_val != rhs_val
            elif op == "in_set":
                if not isinstance(rhs_val, list):
                    raise InvariantViolationError(
                        f"Claim {claim_id!r} invariant {inv_name!r} with op='in_set' resolved non-list rhs",
                        details={"claim_id": claim_id, "invariant": inv_name, "rhs": rhs_val},
                    )
                passed = lhs_val in rhs_val
            else:  # pragma: no cover - guarded by normalize_invariants
                raise ValidationError(f"Unsupported invariant op: {op!r}")

        if not passed:
            custom_msg = inv.get("message")
            detail_str = (
                f"{inv['lhs']}={lhs_val!r} failed {op} {inv['rhs']}={rhs_val!r}"
            )
            msg = (
                f"Claim {claim_id!r} violated invariant {inv_name!r}: {custom_msg} ({detail_str})"
                if custom_msg
                else f"Claim {claim_id!r} violated invariant {inv_name!r}: {detail_str}"
            )
            raise InvariantViolationError(
                msg,
                details={
                    "claim_id": claim_id,
                    "invariant": inv_name,
                    "lhs_spec": inv["lhs"],
                    "lhs_value": lhs_val,
                    "op": op,
                    "rhs_spec": inv["rhs"],
                    "rhs_value": rhs_val,
                    "reason": "INVARIANT_FAILED",
                },
            )
