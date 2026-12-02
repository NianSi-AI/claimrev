"""Zero-plugin baseline verification script for kpi_weekly_report template."""

import csv
import json
import os

rows = {}
week = ""
with open(os.environ["CLAIMREV_DATA_PATH"], newline="", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        week = r["week"]
        rows[r["cohort"]] = {
            "users": int(r["users"]),
            "retained_d7": int(r["retained_d7"]),
            "converted": int(r["converted"]),
        }

c = rows["control"]
t = rows["treatment"]
overall_d7 = (c["retained_d7"] + t["retained_d7"]) / (c["users"] + t["users"]) * 100.0
lift_pp = (t["converted"] / t["users"] - c["converted"] / c["users"]) * 100.0
total_n = c["users"] + t["users"]

out = {
    "metrics": {
        "overall_d7_retention_pct": {
            "metric_key": "overall_d7_retention_pct",
            "label": f"Overall 7-day retention rate ({week}, n={total_n})",
            "value": round(overall_d7, 2),
            "display_value": f"{overall_d7:.2f}",
            "unit": "pct",
            "stat_meaning": "cohort_retention_rate",
            "sample_n": total_n,
        },
        "checkout_conversion_lift_pp": {
            "metric_key": "checkout_conversion_lift_pp",
            "label": f"Treatment vs control conversion lift ({week}, n={total_n})",
            "value": round(lift_pp, 2),
            "display_value": f"+{lift_pp:.2f}" if lift_pp >= 0 else f"{lift_pp:.2f}",
            "unit": "pp",
            "stat_meaning": "absolute_rate_difference",
            "sample_n": total_n,
        },
    },
    "summary": {"week": week, "total_users": total_n},
}

with open(os.environ["CLAIMREV_OUTPUT_JSON"], "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
