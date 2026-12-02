# Template 2: Living Weekly KPI / Analytics Report (Zero-Plugin)

Use this template for recurring business, product, or macro readouts where new CSV/JSON batches arrive every week and you want:
- **Zero-click automation** for benign updates (updating `reporting.as_of_week` is explicitly whitelisted in `policy.mutable_scope_keys`, and revising `K2` when Week-48 lift drops to `+0.70 pp` commits autonomously while `K1` stays `KEEP` at `43.35%`);
- **Hard physical lock** if anyone pressures the agent to secretly lower `launch_bar_pp` from `2.0` to `0.5` so the chart looks green!

## Quick Start

```bash
# 1. Initialize Revision 1 from Week-47 CSV
claimrev --store ~/.claimrev/kpi_weekly init \
  --spec templates/kpi_weekly_report/manifest.json --reset

# 2. Ingest Week-48 CSV batch
claimrev --store ~/.claimrev/kpi_weekly ingest-batch \
  --series-id weekly_kpi_csv \
  --file templates/kpi_weekly_report/data/weekly_kpi_v2.csv \
  --vintage-tag 2026-W48
```
