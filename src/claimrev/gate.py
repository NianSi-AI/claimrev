"""Zero-mouse out-of-band human approval daemon (`claimrev gate`).

Runs in a dedicated human terminal (or separate OS user account) outside the agent's
execution plane. Watches the SQLite ledger for newly blocked `PENDING` decisions:
  - Optionally fires a native desktop notification (macOS Notification Center)
  - Renders a compact terminal diff card showing exact protected scope changes
  - Lets the human resolve and atomically commit in ONE keystroke (1/2/...)
    signed with their Ed25519 private key — no mouse clicking or ID copy-pasting
  - Falls back to launching the local 127.0.0.1 browser UI on demand (`w`)
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import time
from typing import Any, Callable

from .errors import ClaimRevError
from .service import ClaimRevService


def send_desktop_notification(title: str, message: str) -> bool:
    """Best-effort native desktop notification (non-blocking, zero external deps)."""
    if platform.system() == "Darwin" and shutil.which("osascript"):
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        try:
            subprocess.run(
                ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
                capture_output=True,
                timeout=3,
                check=False,
            )
            return True
        except Exception:
            return False
    return False


def format_decision_card(dec: dict[str, Any]) -> str:
    """Render a compact, plain-language terminal card for one PENDING decision."""
    task_info = dec.get("task") or {}
    task_label = task_info.get("title") or task_info.get("id") or dec.get("task_id") or ""
    lines = [
        "=" * 72,
        f"[claimrev gate] PENDING HUMAN APPROVAL  |  {dec['decision_id']}",
        f"Task: {task_label}  |  Reason: {dec['reason_code']}",
        f"Question: {dec['question']}",
        "-" * 72,
    ]
    options = dec.get("options", [])
    for idx, opt in enumerate(options, 1):
        lines.append(f"  [{idx}] {opt['option_id']}  —  {opt['label']}")
        if opt.get("description"):
            lines.append(f"      {opt['description']}")
        sdiffs = opt.get("scope_diffs") or {}
        if sdiffs:
            for cid, diffs in sorted(sdiffs.items()):
                for k, delta in sorted(diffs.items()):
                    lines.append(f"      • {cid} scope.{k}: {delta.get('old')!r} -> {delta.get('new')!r}")
    lines.append("-" * 72)
    lines.append("Keys: [1..N] approve & publish  |  [w] open rich HTML card  |  [s] skip  |  [q] quit")
    lines.append("=" * 72)
    return "\n".join(lines)


class HumanGateRunner:
    """Testable controller for the resident out-of-band human approval gate."""

    def __init__(
        self,
        service: ClaimRevService,
        *,
        signing_private_key_pem: str | None = None,
        notify: bool = True,
        resolved_by: str = "human-gate",
    ) -> None:
        self.service = service
        self.signing_private_key_pem = signing_private_key_pem
        self.notify = notify
        self.resolved_by = resolved_by
        self._notified_ids: set[str] = set()

    def list_pending(self, *, task_id: str | None = None) -> list[dict[str, Any]]:
        all_decs = self.service.list_decisions(task_id=task_id)
        return [d for d in all_decs if d.get("status") == "PENDING"]

    def process_pending_once(
        self,
        *,
        task_id: str | None = None,
        prompt_fn: Callable[[dict[str, Any]], str],
        on_open_web: Callable[[str], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Process every currently pending fresh decision via `prompt_fn(decision_detail)`.

        `prompt_fn` returns:
          - a 1-based option index string (e.g. `"1"`, `"2"`) or exact `option_id`
          - `"w"` to invoke `on_open_web(decision_id)`
          - `"s"` / `""` to skip
          - `"q"` to signal caller to stop
        """
        results: list[dict[str, Any]] = []
        for item in self.list_pending(task_id=task_id):
            did = str(item["decision_id"])
            detail = self.service.get_decision(decision_id=did)
            if not detail["freshness"]["valid"]:
                results.append({"decision_id": did, "action": "stale_skipped", "stale_reasons": detail["freshness"]["stale_reasons"]})
                continue

            if self.notify and did not in self._notified_ids:
                self._notified_ids.add(did)
                send_desktop_notification(
                    "claimrev gate: Human Approval Needed",
                    f"{detail['reason_code']} on {', '.join(detail.get('affected_claims', []))} ({did})",
                )

            choice = (prompt_fn(detail) or "").strip()
            if choice.lower() == "q":
                results.append({"decision_id": did, "action": "quit"})
                break
            if choice.lower() == "w":
                if on_open_web is not None:
                    on_open_web(did)
                results.append({"decision_id": did, "action": "opened_web"})
                continue
            if not choice or choice.lower() == "s":
                results.append({"decision_id": did, "action": "skipped"})
                continue

            options = detail.get("options", [])
            selected_option: str | None = None
            if choice.isdigit():
                idx = int(choice)
                if 1 <= idx <= len(options):
                    selected_option = str(options[idx - 1]["option_id"])
            else:
                valid_ids = {str(o["option_id"]) for o in options}
                if choice in valid_ids:
                    selected_option = choice

            if not selected_option:
                results.append({"decision_id": did, "action": "invalid_choice", "input": choice})
                continue

            res = self.service.resolve_decision(
                decision_id=did,
                selected_option=selected_option,
                resolved_by=self.resolved_by,
                auto_commit=True,
                signing_private_key_pem=self.signing_private_key_pem,
            )
            results.append({"decision_id": did, "action": "resolved", "result": res})
        return results

    def run_forever(
        self,
        *,
        task_id: str | None = None,
        poll_interval_sec: float = 0.5,
        once: bool = False,
    ) -> int:
        """Interactive resident terminal loop for human approvals."""
        import webbrowser
        from .approval_ui import create_approval_server

        print(
            f"[claimrev gate] Watching store {self.service.store_dir} "
            f"(seal={'ON' if self.signing_private_key_pem else 'off'}, notify={'ON' if self.notify else 'off'}). "
            "Press Ctrl+C to stop.",
            flush=True,
        )

        def _prompt(detail: dict[str, Any]) -> str:
            print(format_decision_card(detail), flush=True)
            return input("Select [1..N / w / s / q]: ").strip()

        def _open_web(did: str) -> None:
            server, url, _ = create_approval_server(
                self.service,
                decision_id=did,
                port=0,
                signing_private_key_pem=self.signing_private_key_pem,
            )
            print(f"[claimrev gate] Opened local web UI: {url} (Ctrl+C to return to gate)", flush=True)
            webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()

        try:
            while True:
                try:
                    batch = self.process_pending_once(
                        task_id=task_id,
                        prompt_fn=_prompt,
                        on_open_web=_open_web,
                    )
                    for r in batch:
                        if r["action"] == "resolved":
                            res = r["result"]
                            print(
                                f"[claimrev gate] Confirmed {r['decision_id']} -> option={res['selected_option']} "
                                f"(Rev {res.get('committed_revision')})",
                                flush=True,
                            )
                        elif r["action"] == "invalid_choice":
                            print(f"[claimrev gate] Invalid choice: {r['input']!r}", flush=True)
                        elif r["action"] == "quit":
                            return 0
                except ClaimRevError as exc:
                    print(f"[claimrev gate] Error ({exc.code}): {exc.message}", flush=True)
                if once:
                    return 0
                time.sleep(max(0.1, float(poll_interval_sec)))
        except KeyboardInterrupt:
            print("\n[claimrev gate] Stopped.", flush=True)
            return 0
