"""Isolated diagnostic script runner for agent-authored verification & counterexamples.

Allows an agent to write and run novel Python checks on an archived data batch
when facing an unfamiliar critique, while the host archives the exact script source
(`DIAGNOSTIC_CODE`) and verified output (`METRICS_JSON`) with SHA-256 provenance.

Trust boundary note: In single-account local mode, execution isolation uses a fresh
temporary directory + timeout + immutable host-archived inputs/outputs (documented
as product-interface enforcement, not OS-container sandboxing).
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import resource as _resource
except ImportError:  # pragma: no cover - non-POSIX platforms
    _resource = None

from .errors import ValidationError
from .models import validate_metric_record

_MAX_DIAGNOSTIC_FSIZE_BYTES = 64 * 1024 * 1024  # 64 MiB cap on any file written by a diagnostic script

_SENSITIVE_HOME_SUBDIRS = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".dsh",
    ".claude",
    ".codex",
    ".claimrev-keys",
    ".kube",
    ".docker",
)


def _sb_escape(path: Path) -> str:
    return str(path.resolve()).replace("\\", "\\\\").replace('"', '\\"')


def _build_macos_seatbelt_profile(*, tmp_dir: Path, store_dir: Path | None) -> str:
    """Build a strict macOS Seatbelt profile for diagnostic scripts:
    - Denies all network access (prevents data exfiltration)
    - Denies all file writes except inside `tmp_dir` and `/dev/null`
    - Denies reading sensitive host credential directories and the claimrev ledger `store_dir`
    """
    lines = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        "(deny file-write*)",
        f'(allow file-write* (subpath "{_sb_escape(tmp_dir)}") (literal "/dev/null"))',
    ]
    real_home = Path.home().resolve()
    deny_read_paths: list[Path] = [real_home / sub for sub in _SENSITIVE_HOME_SUBDIRS]
    if store_dir is not None:
        resolved_store = Path(store_dir).expanduser().resolve()
        # Never accidentally deny reading tmp_dir itself if caller nested them
        if resolved_store != tmp_dir.resolve() and resolved_store not in tmp_dir.resolve().parents:
            deny_read_paths.append(resolved_store)
    for dp in deny_read_paths:
        lines.append(f'(deny file-read* (subpath "{_sb_escape(dp)}"))')
    return "\n".join(lines) + "\n"


def _apply_posix_limits() -> None:
    """Apply conservative POSIX resource limits inside the diagnostic subprocess."""
    if _resource is None:
        return
    try:
        soft, hard = _resource.getrlimit(_resource.RLIMIT_FSIZE)
        limit = _MAX_DIAGNOSTIC_FSIZE_BYTES
        if hard != _resource.RLIM_INFINITY:
            limit = min(limit, hard)
        if soft == _resource.RLIM_INFINITY or soft > limit:
            _resource.setrlimit(_resource.RLIMIT_FSIZE, (limit, hard))
    except (OSError, ValueError):
        pass


@dataclass(frozen=True)
class DiagnosticRunResult:
    script_source: str
    exit_code: int
    duration_sec: float
    stdout: str
    stderr: str
    metrics: dict[str, dict[str, Any]]
    summary: dict[str, Any]
    sandbox_backend: str = "subprocess_isolated"


def execute_diagnostic_script(
    *,
    script_source: str,
    input_path: Path,
    series_id: str,
    batch_id: str,
    input_sha256: str,
    timeout_sec: int = 30,
    store_dir: Path | None = None,
    sandbox_mode: str = "auto",
) -> DiagnosticRunResult:
    """Execute an agent-authored Python diagnostic script in an isolated temporary directory.

    Security layers:
      1. Staged read-only (`0444`) copy of input data in a fresh temp directory outside `store/archive/`.
      2. Strictly allow-listed environment variables (host API keys & tokens never passed).
      3. POSIX `RLIMIT_FSIZE` cap and hard wall-clock timeout.
      4. OS-level sandbox (`sandbox-exec` on macOS when `sandbox_mode in {'auto', 'strict'}`):
         denies all outbound/inbound networking, denies all file writes outside temp dir, and
         blocks reading sensitive credential directories (`~/.ssh`, `~/.aws`, `~/.dsh`, `~/.claude`,
         `~/.codex`, `~/.claimrev-keys`) as well as the claimrev ledger `store_dir`.
    """
    if not script_source or not script_source.strip():
        raise ValidationError("Diagnostic script_source must be non-empty")
    if timeout_sec < 1 or timeout_sec > 120:
        raise ValidationError("timeout_sec must be between 1 and 120")

    mode = (sandbox_mode or "auto").strip().lower()
    if mode not in {"auto", "strict", "off"}:
        raise ValidationError(f"Invalid sandbox_mode {sandbox_mode!r}; expected 'auto', 'strict', or 'off'")

    with tempfile.TemporaryDirectory(prefix="claimrev_diag_") as tmpdir:
        tmp = Path(tmpdir).resolve()
        script_file = tmp / "diagnostic.py"
        output_file = tmp / "metrics.json"
        staged_input = tmp / f"input{input_path.suffix}"
        shutil.copy2(input_path, staged_input)
        os.chmod(staged_input, 0o444)
        script_file.write_text(script_source, encoding="utf-8")

        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp),
            "TMPDIR": str(tmp),
            "PYTHONNOUSERSITE": "1",
            "CLAIMREV_DATA_PATH": str(staged_input),
            "CLAIMREV_SERIES_ID": series_id,
            "CLAIMREV_BATCH_ID": batch_id,
            "CLAIMREV_INPUT_SHA256": input_sha256,
            "CLAIMREV_OUTPUT_JSON": str(output_file),
        }

        cmd = [sys.executable, str(script_file)]
        sandbox_backend = "subprocess_isolated"
        sandbox_exec_bin = shutil.which("sandbox-exec")
        if mode in {"auto", "strict"} and platform.system() == "Darwin" and sandbox_exec_bin:
            profile_file = tmp / "claimrev_sandbox.sb"
            profile_file.write_text(
                _build_macos_seatbelt_profile(tmp_dir=tmp, store_dir=store_dir),
                encoding="utf-8",
            )
            cmd = [sandbox_exec_bin, "-f", str(profile_file), *cmd]
            sandbox_backend = "macos_sandbox_exec"
        elif mode == "strict":
            raise ValidationError(
                "sandbox_mode='strict' requested, but no supported OS sandbox backend is available on this platform"
            )

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(tmp),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
                preexec_fn=_apply_posix_limits if _resource is not None else None,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValidationError(
                f"Diagnostic script timed out after {timeout_sec}s",
                details={"timeout_sec": timeout_sec, "stdout": (exc.stdout or "")[:2000]},
            )
        finally:
            try:
                if staged_input.exists():
                    os.chmod(staged_input, 0o644)
            except OSError:
                pass
        elapsed = round(time.monotonic() - t0, 3)

        if proc.returncode != 0:
            raise ValidationError(
                f"Diagnostic script exited with code {proc.returncode}",
                details={
                    "exit_code": proc.returncode,
                    "sandbox_backend": sandbox_backend,
                    "stdout": proc.stdout[:4000],
                    "stderr": proc.stderr[:4000],
                },
            )

        if not output_file.is_file():
            raise ValidationError(
                "Diagnostic script succeeded (exit 0) but did not write CLAIMREV_OUTPUT_JSON",
                details={"stdout": proc.stdout[:4000], "stderr": proc.stderr[:2000]},
            )

        try:
            out_data = json.loads(output_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValidationError(
                f"CLAIMREV_OUTPUT_JSON is not valid JSON: {exc}",
                details={"stdout": proc.stdout[:2000]},
            )

        if not isinstance(out_data, dict):
            raise ValidationError("CLAIMREV_OUTPUT_JSON must be a JSON object")

        raw_metrics = out_data.get("metrics")
        if not isinstance(raw_metrics, dict) or not raw_metrics:
            raise ValidationError(
                "CLAIMREV_OUTPUT_JSON must include a non-empty 'metrics' dict",
                details={"keys": sorted(out_data.keys())},
            )

        validated_metrics: dict[str, dict[str, Any]] = {}
        for key, rec in raw_metrics.items():
            if not isinstance(rec, dict):
                raise ValidationError(f"metrics[{key!r}] must be an object")
            enriched = dict(rec)
            enriched.setdefault("metric_key", key)
            enriched.setdefault("algorithm_version", "agent_diagnostic_script")
            enriched.setdefault("sample_id", f"{series_id}:{batch_id}")
            validate_metric_record(enriched)
            if enriched["metric_key"] != key:
                raise ValidationError(
                    f"Metric key mismatch: dict key {key!r} != metric_key {enriched['metric_key']!r}"
                )
            validated_metrics[key] = enriched

        summary = out_data.get("summary")
        if not isinstance(summary, dict):
            summary = {}

        return DiagnosticRunResult(
            script_source=script_source,
            exit_code=proc.returncode,
            duration_sec=elapsed,
            stdout=proc.stdout[:8000],
            stderr=proc.stderr[:4000],
            metrics=validated_metrics,
            summary=summary,
            sandbox_backend=sandbox_backend,
        )
