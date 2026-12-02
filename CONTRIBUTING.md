# Contributing to `claimrev`

Thank you for your interest in contributing to `claimrev`!

## Core Architectural Invariants

Every pull request must preserve these load-bearing invariants:

1. **Zero domain coupling in `src/claimrev/*.py`**: Core modules must never reference domain-specific datasets, metrics, or examples (verified automatically by `tests/test_evidence_driven.py`). Domain plugins belong under `src/claimrev/examples/` or external packages loaded via `CLAIMREV_PLUGINS`.
2. **Strict out-of-band human approval**: Human approval actions (`resolve_decision`, `approve`, `approve-web`) must **never** be exposed as MCP tools (verified by `tests/test_mcp_protocol.py`).
3. **Neutral tool affordances**: MCP tool schemas, descriptions, and computation outputs must report objective facts and avoid prescriptive labels or suggested perturbation defaults that bias agents into unsolicited revisions.
4. **Epistemic symmetry**: Both capitulating to invalid critiques and over-defending against valid critiques are failure modes. Any `DEFENDS_AGAINST` claim must cite fresh empirical evidence (`ERR_UNGROUNDED_DEFENSE`).

## Local Development Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest -v
```

## Running Packaging Checks

```bash
python -m build
twine check dist/*
```

## Pull Request Checklist

- All offline tests pass (`pytest -v`) with no API keys required.
- New host guards include both positive (rejection) and negative (valid flow) unit tests.
- Core invariants above remain intact.
- Document user-facing changes in `CHANGELOG.md`.
