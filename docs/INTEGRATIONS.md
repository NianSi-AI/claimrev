# Multi-Harness Integration Guide (`claimrev`)

`claimrev` is a standard Python `stdio` **Model Context Protocol (MCP)** server with zero harness lock-in. It runs identically on **Claude Code**, **OpenAI Codex CLI**, **Cursor**, and **DeepSeek Harness (`dsh`)**.

> **Security invariant across every harness**: The MCP server exposes **only 7 agent-side tools** (`get_task_state`, `get_claim`, `ingest_shock`, `run_computation`, `run_diagnostic`, `propose_revision`, `commit_revision`). Human approval (`claimrev approve-web` / `claimrev approve`) is strictly out-of-band and **never** registered as an MCP tool.

---

## 0. Install `claimrev`

### Option A — From source (recommended for local development)

```bash
git clone https://github.com/NianSi-AI/claimrev.git
cd claimrev
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Option B — Zero-clone via `uvx` (from GitHub, or PyPI once published)

```bash
# Run directly from GitHub without cloning
uvx --from git+https://github.com/NianSi-AI/claimrev.git claimrev-mcp --store ~/.claimrev/default

# Or once published on PyPI:
# pip install claimrev
# uvx claimrev-mcp --store ~/.claimrev/default
```

### Bootstrap a store (zero-plugin manifest OR sample plugins)

```bash
# Zero-plugin Template 1: Post-draft paper rebuttal & ablation baton-pass (no Python plugin!)
claimrev --store ~/.claimrev/paper init --spec templates/paper_rebuttal/manifest.json --reset

# Zero-plugin Template 2: Recurring weekly KPI living report (no Python plugin!)
claimrev --store ~/.claimrev/kpi init --spec templates/kpi_weekly_report/manifest.json --reset

# Optional: Enable Ed25519 cryptographic human approval seals (defeats same-UID SQLite tampering)
claimrev --store ~/.claimrev/paper seal-init --key-out ~/.claimrev-keys/paper.key

# Optional: Pin explicit object boundaries (e.g. freeze claim P1 or whitelist benign metadata keys)
claimrev --store ~/.claimrev/paper policy --freeze P1 --mutable-scope "notes.*"

# Sample plugin 1: JWST astrophysics width-luminosity ledger
claimrev --store ~/.claimrev/lrd seed-module --spec claimrev.examples.lrd_width.seed:seed_initial_report --reset

# Sample plugin 2: Federal Reserve ALFRED PAYEMS macro revision ledger
claimrev --store ~/.claimrev/payems seed-module --spec claimrev.examples.alfred_payems.seed:seed_initial_report --reset
```

---

## 1. Claude Code

Register `claimrev` as a stdio MCP server:

```bash
claude mcp add claimrev \
  -e CLAIMREV_STORE="$HOME/.claimrev/lrd" \
  -e CLAIMREV_PLUGINS="claimrev.examples.lrd_width.computations:register" \
  -- /path/to/claimrev/.venv/bin/claimrev-mcp
```

*(For zero-plugin generic usage on your own CSV/JSON data, omit `CLAIMREV_PLUGINS`.)*

Install the companion `SKILL.md` (optional, improves workflow adherence):

```bash
mkdir -p ~/.claude/skills
ln -s /path/to/claimrev/skills/claimrev ~/.claude/skills/claimrev
```

---

## 2. OpenAI Codex CLI

Register `claimrev` via `codex mcp add` (or add to `~/.codex/config.toml`):

```bash
codex mcp add claimrev \
  --env CLAIMREV_STORE="$HOME/.claimrev/lrd" \
  --env CLAIMREV_PLUGINS="claimrev.examples.lrd_width.computations:register" \
  -- /path/to/claimrev/.venv/bin/claimrev-mcp
```

Or in `~/.codex/config.toml`:

```toml
[mcp_servers.claimrev]
command = "/path/to/claimrev/.venv/bin/claimrev-mcp"
args = []

[mcp_servers.claimrev.env]
CLAIMREV_STORE = "/Users/you/.claimrev/lrd"
CLAIMREV_PLUGINS = "claimrev.examples.lrd_width.computations:register"
```

Install the companion `SKILL.md`:

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
ln -s /path/to/claimrev/skills/claimrev "${CODEX_HOME:-$HOME/.codex}/skills/claimrev"
```

---

## 3. Cursor

Add to `.cursor/mcp.json` (project-level) or `~/.cursor/mcp.json` (user-level):

```json
{
  "mcpServers": {
    "claimrev": {
      "command": "/path/to/claimrev/.venv/bin/claimrev-mcp",
      "args": [],
      "env": {
        "CLAIMREV_STORE": "/Users/you/.claimrev/lrd",
        "CLAIMREV_PLUGINS": "claimrev.examples.lrd_width.computations:register"
      }
    }
  }
}
```

---

## 4. DeepSeek Harness (`dsh`)

Use the bundled Cordis patch overlay [`dsh/claimrev.patch.yml`](../dsh/claimrev.patch.yml):

```bash
CLAIMREV_MCP_BIN="$PWD/.venv/bin/claimrev-mcp" \
CLAIMREV_STORE="$HOME/.claimrev/lrd" \
CLAIMREV_PLUGINS="claimrev.examples.lrd_width.computations:register" \
dsh --patch dsh/claimrev.patch.yml
```

---

## 5. Zero-Mouse Out-of-Band Human Approval (`claimrev gate` & Ed25519 Sealing)

Whenever a revision attempts to alter a protected default `scope` key, the host blocks publication (`AWAITING_DECISION` / `UNAPPROVED_SCOPE_SHIFT`).

**Recommended zero-mouse workflow**: keep `claimrev gate` running in a dedicated human terminal (never inside the agent's shell):

```bash
claimrev --store "$HOME/.claimrev/paper" gate --key "$HOME/.claimrev-keys/paper.key"
```

When the agent hits a protected scope gate, `claimrev gate` sends a native desktop notification and renders a compact diff card — press **`1` or `2`** to sign with your Ed25519 private key and atomically publish (or press **`w`** only if you want to inspect the full HTML card in your browser). Pin `CLAIMREV_APPROVAL_PUBKEY_PATH="$HOME/.claimrev/paper/approval_pubkey.pem"` in your MCP config so even direct SQLite edits cannot bypass the cryptographic seal.

For one-off browser approval without running `gate`:

```bash
claimrev --store "$HOME/.claimrev/paper" approve-web --key "$HOME/.claimrev-keys/paper.key"
```

---

## 6. Clean-Slate Cross-Section Audit Pack (`claimrev audit-pack` & Optional `claimrev-audit` Skill)

After multi-round or multi-section revisions, export a **zero-history, code-blind** snapshot bundle to audit in a fresh blank window (preventing patch tunnel vision and macro/variable-name blind spots):

```bash
claimrev --store "$HOME/.claimrev/paper" audit-pack \
  --manuscript ./rendered_paper.md \
  --out ./audit_pack.md
```

An optional, standalone universal audit playbook skill is available at [`skills/claimrev-audit/SKILL.md`](../skills/claimrev-audit/SKILL.md) (install separately from `skills/claimrev` if you want the 6-rule independent audit discipline across Claude Code / Codex CLI / Cursor / `dsh`).
