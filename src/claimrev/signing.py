"""Asymmetric Ed25519 cryptographic sealing for out-of-band human approvals.

Why asymmetric (Ed25519) instead of symmetric HMAC?
In local single-account deployments, `claimrev-mcp` needs to VERIFY a human approval
before `commit_revision` publishes a scope change. With Ed25519:
  - The PUBLIC key can be readable by `claimrev-mcp` (or pinned via `CLAIMREV_APPROVAL_PUBKEY_PATH`).
  - The PRIVATE key stays strictly outside the agent workspace and store (e.g. `~/.claimrev-keys/`,
    held only by the human CLI or `claimrev gate` daemon, or a separate OS account).
Even if a prompt-injected agent with shell access executes `sqlite3` to overwrite
`decisions.status = 'RESOLVED'`, it CANNOT forge a valid Ed25519 signature over the
frozen proposal snapshot without the human's private key.
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .errors import ApprovalSignatureError, ValidationError
from .models import canonical_json


def generate_keypair() -> tuple[str, str]:
    """Generate a fresh Ed25519 keypair and return `(private_pem, public_pem)`."""
    priv = Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def save_keypair(priv_path: Path, pub_path: Path) -> tuple[str, str, str]:
    """Generate and persist an Ed25519 keypair with `0600` private-key permissions.

    Returns `(private_pem, public_pem, key_id)`.
    """
    priv_pem, pub_pem = generate_keypair()
    priv_path = Path(priv_path).expanduser().resolve()
    pub_path = Path(pub_path).expanduser().resolve()
    priv_path.parent.mkdir(parents=True, exist_ok=True)
    pub_path.parent.mkdir(parents=True, exist_ok=True)

    # Atomic restrictive write for private key
    fd = os.open(str(priv_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, priv_pem.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(priv_path, 0o600)

    pub_path.write_text(pub_pem, encoding="utf-8")
    os.chmod(pub_path, 0o644)
    return priv_pem, pub_pem, pubkey_fingerprint(pub_pem)


def load_private_key_pem(path: str | Path) -> str:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ApprovalSignatureError(f"Human signing private key not found: {p}")
    return p.read_text(encoding="utf-8")


def load_public_key_pem(path: str | Path) -> str:
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ApprovalSignatureError(f"Approval public key not found: {p}")
    return p.read_text(encoding="utf-8")


def pubkey_fingerprint(public_pem: str) -> str:
    """Stable short fingerprint (`ed25519:<16 hex chars>`) of an Ed25519 public key."""
    pub = serialization.load_pem_public_key(public_pem.encode("utf-8"))
    if not isinstance(pub, Ed25519PublicKey):
        raise ValidationError("Expected an Ed25519 public key")
    raw = pub.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return f"ed25519:{hashlib.sha256(raw).hexdigest()[:16]}"


def canonical_approval_message(
    *,
    task_id: str,
    decision_id: str,
    proposal_id: str,
    snapshot_sha256: str,
    selected_option: str,
    resolved_by: str,
) -> bytes:
    """Deterministic byte payload signed by the human approver.

    Includes `snapshot_sha256` so post-approval tampering with `proposals.options_snapshot_json`
    invalidates the signature.
    """
    payload = {
        "schema": "claimrev.approval.v1",
        "task_id": str(task_id),
        "decision_id": str(decision_id),
        "proposal_id": str(proposal_id),
        "snapshot_sha256": str(snapshot_sha256),
        "selected_option": str(selected_option),
        "resolved_by": str(resolved_by),
    }
    return canonical_json(payload).encode("utf-8")


def sign_approval(
    private_pem: str,
    *,
    task_id: str,
    decision_id: str,
    proposal_id: str,
    snapshot_sha256: str,
    selected_option: str,
    resolved_by: str,
) -> tuple[str, str]:
    """Sign a decision resolution with the human's Ed25519 private key.

    Returns `(signature_b64, key_id)`.
    """
    try:
        priv = serialization.load_pem_private_key(private_pem.encode("utf-8"), password=None)
    except Exception as exc:
        raise ApprovalSignatureError(f"Failed to load Ed25519 private key: {exc}") from exc
    if not isinstance(priv, Ed25519PrivateKey):
        raise ApprovalSignatureError("Approval signing key must be an Ed25519 private key")

    msg = canonical_approval_message(
        task_id=task_id,
        decision_id=decision_id,
        proposal_id=proposal_id,
        snapshot_sha256=snapshot_sha256,
        selected_option=selected_option,
        resolved_by=resolved_by,
    )
    sig = priv.sign(msg)
    pub_pem = priv.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return base64.b64encode(sig).decode("ascii"), pubkey_fingerprint(pub_pem)


def verify_approval(
    public_pem: str,
    signature_b64: str,
    *,
    task_id: str,
    decision_id: str,
    proposal_id: str,
    snapshot_sha256: str,
    selected_option: str,
    resolved_by: str,
) -> bool:
    """Verify an Ed25519 human approval signature over the canonical approval payload."""
    try:
        pub = serialization.load_pem_public_key(public_pem.encode("utf-8"))
        if not isinstance(pub, Ed25519PublicKey):
            return False
        sig = base64.b64decode(signature_b64.encode("ascii"), validate=True)
        msg = canonical_approval_message(
            task_id=task_id,
            decision_id=decision_id,
            proposal_id=proposal_id,
            snapshot_sha256=snapshot_sha256,
            selected_option=selected_option,
            resolved_by=resolved_by,
        )
        pub.verify(sig, msg)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
