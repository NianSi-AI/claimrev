"""Explicit object-level permission policies for claimrev tasks.

Solves blurry agent operating boundaries ("which objects may this agent mutate autonomously
vs. which require out-of-band human sign-off vs. which are completely read-only?") by
replacing blanket prompt trust with fail-closed host rules:

- `frozen_claims`: claim_ids that CANNOT be modified (action != KEEP, altered statement,
  or altered scope raises `ERR_OBJECT_BOUNDARY_VIOLATION`).
- `allowed_target_claims`: optional explicit allow-list of claim_ids the agent is allowed
  to revise; any claim outside the allow-list is read-only.
- `mutable_scope_keys`: dotted scope key paths (or `prefix.*` globs) that the agent may
  update autonomously WITHOUT triggering human approval (reduces mouse-click fatigue for
  benign metadata while keeping all other scope keys fail-closed protected).
- `require_human_seal` / `approval_pubkey_pem`: require a valid Ed25519 human signature on
  every resolved decision before `commit_revision` will publish it.
"""

from __future__ import annotations

from typing import Any

from .errors import ObjectBoundaryViolationError, ValidationError


def normalize_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and canonicalize a task policy object."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("task policy must be a JSON object", details={"got_type": type(raw).__name__})

    out: dict[str, Any] = {}

    if "frozen_claims" in raw and raw["frozen_claims"] is not None:
        fc = raw["frozen_claims"]
        if not isinstance(fc, list) or not all(isinstance(x, str) and x.strip() for x in fc):
            raise ValidationError("policy.frozen_claims must be a list of non-empty strings")
        out["frozen_claims"] = sorted({x.strip() for x in fc})

    if "allowed_target_claims" in raw and raw["allowed_target_claims"] is not None:
        ac = raw["allowed_target_claims"]
        if not isinstance(ac, list) or not all(isinstance(x, str) and x.strip() for x in ac):
            raise ValidationError("policy.allowed_target_claims must be a list of non-empty strings")
        out["allowed_target_claims"] = sorted({x.strip() for x in ac})

    if "mutable_scope_keys" in raw and raw["mutable_scope_keys"] is not None:
        mk = raw["mutable_scope_keys"]
        if not isinstance(mk, list) or not all(isinstance(x, str) and x.strip() for x in mk):
            raise ValidationError("policy.mutable_scope_keys must be a list of non-empty dotted key strings")
        out["mutable_scope_keys"] = sorted({x.strip() for x in mk})

    if "require_human_seal" in raw and raw["require_human_seal"] is not None:
        if not isinstance(raw["require_human_seal"], bool):
            raise ValidationError("policy.require_human_seal must be a boolean")
        out["require_human_seal"] = raw["require_human_seal"]

    if "approval_pubkey_pem" in raw and raw["approval_pubkey_pem"] is not None:
        pem = str(raw["approval_pubkey_pem"]).strip()
        if not pem:
            raise ValidationError("policy.approval_pubkey_pem must be non-empty when set")
        out["approval_pubkey_pem"] = pem

    if "enforce_downstream_review" in raw and raw["enforce_downstream_review"] is not None:
        if not isinstance(raw["enforce_downstream_review"], bool):
            raise ValidationError("policy.enforce_downstream_review must be a boolean")
        out["enforce_downstream_review"] = raw["enforce_downstream_review"]

    return out


def _scope_key_matches_pattern(dotted_key: str, pattern: str) -> bool:
    if pattern == dotted_key:
        return True
    if pattern.endswith(".*"):
        prefix = pattern[:-1]  # keeps trailing '.'
        return dotted_key.startswith(prefix)
    return False


def is_scope_key_mutable(policy: dict[str, Any], dotted_key: str) -> bool:
    """Return True ONLY when dotted_key is explicitly whitelisted as autonomous/mutable."""
    for pat in policy.get("mutable_scope_keys", []):
        if _scope_key_matches_pattern(dotted_key, pat):
            return True
    return False


def split_scope_diffs(
    policy: dict[str, Any],
    scope_diffs: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Partition per-claim scope diffs into (protected_diffs, autonomous_diffs).

    Fail-closed: every changed scope key is protected unless explicitly listed in
    `policy.mutable_scope_keys`.
    """
    protected: dict[str, dict[str, Any]] = {}
    autonomous: dict[str, dict[str, Any]] = {}
    for cid, key_diffs in scope_diffs.items():
        prot_for_cid: dict[str, Any] = {}
        auto_for_cid: dict[str, Any] = {}
        for dotted_key, delta in key_diffs.items():
            if is_scope_key_mutable(policy, dotted_key):
                auto_for_cid[dotted_key] = delta
            else:
                prot_for_cid[dotted_key] = delta
        if prot_for_cid:
            protected[cid] = prot_for_cid
        if auto_for_cid:
            autonomous[cid] = auto_for_cid
    return protected, autonomous


def check_claim_object_boundaries(
    policy: dict[str, Any],
    validated_changes: list[dict[str, Any]],
) -> None:
    """Enforce explicit claim-level read-only / allow-list object boundaries."""
    frozen = set(policy.get("frozen_claims", []))
    allowed_raw = policy.get("allowed_target_claims")
    allowed = set(allowed_raw) if allowed_raw is not None else None

    for ch in validated_changes:
        cid = str(ch["claim_id"])
        action = str(ch["action"]).upper()
        stmt_changed = str(ch["statement"]).strip() != str(ch["previous_statement"]).strip()
        scope_changed = bool(ch.get("scope_diff"))
        mutates = (action != "KEEP") or stmt_changed or scope_changed

        if not mutates:
            continue

        if cid in frozen:
            raise ObjectBoundaryViolationError(
                f"Claim {cid!r} is frozen (read-only) by task policy and cannot be modified "
                f"(attempted action={action!r}, scope_changed={scope_changed}).",
                details={
                    "claim_id": cid,
                    "action": action,
                    "statement_changed": stmt_changed,
                    "scope_changed": scope_changed,
                    "reason": "FROZEN_CLAIM",
                },
            )

        if allowed is not None and cid not in allowed:
            raise ObjectBoundaryViolationError(
                f"Claim {cid!r} is outside policy.allowed_target_claims ({sorted(allowed)}) "
                f"and cannot be modified (attempted action={action!r}).",
                details={
                    "claim_id": cid,
                    "action": action,
                    "allowed_target_claims": sorted(allowed),
                    "reason": "OUTSIDE_ALLOWED_TARGETS",
                },
            )
