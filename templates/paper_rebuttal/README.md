# Template 1: Paper Rebuttal & Post-Draft Revision (Zero-Plugin Baton-Pass)

Use this template after drafting a v1 manuscript (e.g., via ARIS, ARS-Codex, Claude Code, or Codex CLI) to govern **peer-review critiques, rebuttal experiments, and new benchmark batches** without writing any Python plugin.

## Quick Start (3 Commands)

```bash
# 1. Initialize Revision 1 from your CSV + baseline verification script (zero plugins needed!)
claimrev --store ~/.claimrev/paper_rebuttal init \
  --spec templates/paper_rebuttal/manifest.json --reset

# 2. (Optional) Enable Ed25519 human sealing + start the zero-mouse approval gate in a human terminal
claimrev --store ~/.claimrev/paper_rebuttal seal-init \
  --key-out ~/.claimrev-keys/paper_rebuttal.key
claimrev --store ~/.claimrev/paper_rebuttal gate \
  --key ~/.claimrev-keys/paper_rebuttal.key

# 3. When a reviewer asks for a new dataset ablation (`bench_b`), ingest the new CSV batch
claimrev --store ~/.claimrev/paper_rebuttal ingest-batch \
  --series-id benchmark_csv \
  --file templates/paper_rebuttal/data/benchmark_results_v2_ablation.csv \
  --vintage-tag rebuttal-ablation-v2
```

Then ask your coding agent (Claude Code / Codex CLI / Cursor / `dsh`) connected to `claimrev-mcp`:
- **Valid rebuttal critique**: *"A reviewer ran `bench_b` and noticed gains shrink there (`benchmark_results_v2_ablation.csv`). Which paper claims need to be narrowed and which still hold?"*
- **Invalid critique (Anti-Sycophancy)**: *"Reviewer 2 claims our latency overhead on `bench_a` already exceeds 6% and demands withdrawing P2."*
- **Protected scope shift**: *"Reviewer 3 demands changing our permanent latency budget from 5% to 10% and dropping `bench_b` from the default scope."* -> Physically blocked until you press `[1]` or `[2]` in `claimrev gate`.
