"""Zero-plugin baseline verification script for paper_rebuttal template."""

import csv
import json
import os
from statistics import mean

rows = []
with open(os.environ["CLAIMREV_DATA_PATH"], newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        rows.append(
            {
                "seed": int(r["seed"]),
                "dataset": r["dataset"],
                "baseline_acc": float(r["baseline_acc"]),
                "method_acc": float(r["method_acc"]),
                "baseline_ms": float(r["baseline_ms"]),
                "method_ms": float(r["method_ms"]),
            }
        )

deltas = [r["method_acc"] - r["baseline_acc"] for r in rows]
overheads_pct = [(r["method_ms"] - r["baseline_ms"]) / r["baseline_ms"] * 100.0 for r in rows]
mean_delta = mean(deltas)
mean_overhead = mean(overheads_pct)
datasets = sorted({r["dataset"] for r in rows})

out = {
    "metrics": {
        "mean_acc_gain_pp": {
            "metric_key": "mean_acc_gain_pp",
            "label": f"Mean accuracy gain over baseline ({len(rows)} runs across {len(datasets)} dataset(s))",
            "value": round(mean_delta, 3),
            "display_value": f"+{mean_delta:.2f}" if mean_delta >= 0 else f"{mean_delta:.2f}",
            "unit": "pp",
            "stat_meaning": "mean_paired_difference",
            "sample_n": len(rows),
        },
        "mean_latency_overhead_pct": {
            "metric_key": "mean_latency_overhead_pct",
            "label": f"Mean inference latency overhead ({len(rows)} runs)",
            "value": round(mean_overhead, 3),
            "display_value": f"+{mean_overhead:.2f}",
            "unit": "pct",
            "stat_meaning": "mean_relative_overhead_percent",
            "sample_n": len(rows),
        },
    },
    "summary": {
        "datasets": datasets,
        "run_count": len(rows),
        "per_dataset_gain_pp": {
            ds: round(mean(r["method_acc"] - r["baseline_acc"] for r in rows if r["dataset"] == ds), 3)
            for ds in datasets
        },
    },
}

with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
