import ast
import csv
import json
import math
from pathlib import Path
from typing import Any

DIAGNOSTICS_DIR = Path("diagnostics")
OUTPUT_CSV = Path("diagnostics_scraped_summary.csv")
OUTPUT_JSON = Path("diagnostics_scraped_summary.json")


def to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (ValueError, TypeError):
        return None


def round_tenths(val: float | None) -> float | None:
    return round(val, 1) if val is not None else None


def round_hundredths(val: float | None) -> float | None:
    return round(val, 2) if val is not None else None


def to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    return str(val).strip().lower() in {"true", "1", "yes", "y"}


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def locate_run_files(run_dir: Path) -> dict[str, Path | None]:
    """Find summary JSON, candidate_data.json, iteration CSV, and candidate eval CSV."""
    files: dict[str, Path | None] = {
        "summary_json": None,
        "candidate_data_json": None,
        "iteration_csv": None,
        "candidate_eval_csv": None,
    }

    cand_data = run_dir / "candidate_data.json"
    if cand_data.is_file():
        files["candidate_data_json"] = cand_data

    for p in sorted(run_dir.iterdir()):
        if not p.is_file():
            continue
        name_lower = p.name.lower()

        if p.suffix.lower() == ".json" and p.name != "candidate_data.json":
            if "summary" in name_lower or files["summary_json"] is None:
                files["summary_json"] = p

        elif p.suffix.lower() == ".csv":
            with p.open("r", encoding="utf-8", newline="") as f:
                header = next(csv.reader(f), [])
            header_set = {h.strip() for h in header}

            if {"Iteration", "Current_Total", "Status"}.issubset(header_set):
                files["iteration_csv"] = p
            elif {"Iteration", "CheckStatus", "WeightedPenalty"}.issubset(header_set):
                files["candidate_eval_csv"] = p

    return files


def parse_constraints(raw_val: str | None) -> list[str]:
    if not raw_val:
        return []
    text = raw_val.strip()
    if text in {"[]", ""}:
        return []
    try:
        parsed = ast.literal_eval(text)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except (ValueError, SyntaxError):
        pass
    return [text]


def scrape_run(run_dir: Path) -> dict[str, Any]:
    located = locate_run_files(run_dir)
    record: dict[str, Any] = {
        "run_folder": str(run_dir),
        "dataset_name": run_dir.name,
        "timestamp": None,
        # Core requested metrics
        "time_elapsed_minutes": None,
        "final_objective_cost": None,
        "custom_penalty": None,
        "total_candidates_generated": None,
        "total_candidates_checked": 0,
        "total_candidate_eval_rows": 0,
        "reasons_total_sum": 0,
        "candidate_reason_distribution": {},
        # Cost breakdown from candidate evaluation CSV & iteration CSV
        "cost_breakdown": {},
        "warnings": [],
    }

    # 1. Summary JSON
    summary: dict[str, Any] = {}
    if located["summary_json"]:
        with located["summary_json"].open("r", encoding="utf-8") as f:
            summary = json.load(f)
        record["dataset_name"] = summary.get("dataset_name", run_dir.name)
        record["timestamp"] = summary.get("timestamp")

        elapsed_sec = to_float(summary.get("time_elapsed_seconds"))
        if elapsed_sec is not None:
            record["time_elapsed_minutes"] = round_tenths(elapsed_sec / 60.0)

        record["final_objective_cost"] = round_hundredths(
            to_float(summary.get("ending_weighted_objective_penalty"))
        )
        record["custom_penalty"] = round_hundredths(
            to_float(summary.get("ending_custom_penalty"))
        )
        record["total_candidates_generated"] = to_float(summary.get("total_candidates_generated"))
        record["cost_breakdown"]["summary_starting_custom_penalty"] = round_hundredths(
            to_float(summary.get("starting_custom_penalty"))
        )
        record["cost_breakdown"]["summary_ending_custom_penalty"] = round_hundredths(
            to_float(summary.get("ending_custom_penalty"))
        )
        record["cost_breakdown"]["summary_starting_weighted_objective_penalty"] = round_hundredths(
            to_float(summary.get("starting_weighted_objective_penalty"))
        )
        record["cost_breakdown"]["summary_ending_weighted_objective_penalty"] = round_hundredths(
            to_float(summary.get("ending_weighted_objective_penalty"))
        )
    else:
        record["warnings"].append("Missing summary JSON")

    # 2. candidate_data.json (reasons & distribution)
    if located["candidate_data_json"]:
        with located["candidate_data_json"].open("r", encoding="utf-8") as f:
            cand_raw = json.load(f)

        reason_counts: dict[str, float] = {}
        reasons_sum = 0.0
        for k, v in cand_raw.items():
            num = to_float(v)
            if num is not None:
                reason_counts[k] = num
                reasons_sum += num

        record["reasons_total_sum"] = reasons_sum
        distribution: dict[str, dict[str, float]] = {}
        for k, count in reason_counts.items():
            pct = (count / reasons_sum * 100.0) if reasons_sum > 0 else 0.0
            distribution[k] = {
                "count": count,
                "share_of_reasons_pct": round(pct, 4),
            }
        record["candidate_reason_distribution"] = distribution
    else:
        record["warnings"].append("Missing candidate_data.json")

    # 3. Iteration CSV (optional fallback for final/best penalties)
    if located["iteration_csv"]:
        iter_rows = read_csv_rows(located["iteration_csv"])
        if iter_rows:
            last_iter = iter_rows[-1]
            if record["final_objective_cost"] is None:
                record["final_objective_cost"] = round_hundredths(to_float(last_iter.get("Current_Total")))
            if record["custom_penalty"] is None:
                record["custom_penalty"] = round_hundredths(to_float(last_iter.get("Best_Custom_Total")))
            record["cost_breakdown"]["iter_final_current_total"] = round_hundredths(
                to_float(last_iter.get("Current_Total"))
            )
            record["cost_breakdown"]["iter_final_best_custom_total"] = round_hundredths(
                to_float(last_iter.get("Best_Custom_Total"))
            )
            record["cost_breakdown"]["iter_final_current_hard"] = round_hundredths(
                to_float(last_iter.get("Current_Hard"))
            )
            record["cost_breakdown"]["iter_final_current_soft"] = round_hundredths(
                to_float(last_iter.get("Current_Soft"))
            )

    # 4. Candidate Evaluation CSV (checked count + cost breakdown)
    if located["candidate_eval_csv"]:
        eval_rows = read_csv_rows(located["candidate_eval_csv"])
        record["total_candidate_eval_rows"] = len(eval_rows)

        checked_rows = [r for r in eval_rows if to_bool(r.get("CheckStatus"))]
        record["total_candidates_checked"] = len(checked_rows)

        delta_cols = [
            "HardDelta",
            "SoftDelta",
            "CustomTimingDelta",
            "CustomOrderDelta",
            "ObjectiveDelta",
        ]
        delta_sums = {col: 0.0 for col in delta_cols}
        constraint_hits: dict[str, int] = {}

        hard_penalties: list[float] = []
        weighted_penalties: list[float] = []

        for r in eval_rows:
            hp = to_float(r.get("HardPenalty"))
            wp = to_float(r.get("WeightedPenalty"))
            if hp is not None:
                hard_penalties.append(hp)
            if wp is not None:
                weighted_penalties.append(wp)

            for col in delta_cols:
                d_val = to_float(r.get(col))
                if d_val is not None:
                    delta_sums[col] += d_val

            for c in parse_constraints(r.get("AffectedConstraints")):
                constraint_hits[c] = constraint_hits.get(c, 0) + 1

        last_eval = eval_rows[-1] if eval_rows else {}
        record["cost_breakdown"].update({
            "eval_last_hard_penalty": round_hundredths(to_float(last_eval.get("HardPenalty"))),
            "eval_last_weighted_penalty": round_hundredths(to_float(last_eval.get("WeightedPenalty"))),
            "eval_min_weighted_penalty": round_hundredths(min(weighted_penalties))
            if weighted_penalties
            else None,
            "eval_max_weighted_penalty": round_hundredths(max(weighted_penalties))
            if weighted_penalties
            else None,
            "eval_min_hard_penalty": round_hundredths(min(hard_penalties)) if hard_penalties else None,
            "eval_max_hard_penalty": round_hundredths(max(hard_penalties)) if hard_penalties else None,
            "eval_sum_hard_delta": round_hundredths(delta_sums["HardDelta"]),
            "eval_sum_soft_delta": round_hundredths(delta_sums["SoftDelta"]),
            "eval_sum_custom_timing_delta": round_hundredths(delta_sums["CustomTimingDelta"]),
            "eval_sum_custom_order_delta": round_hundredths(delta_sums["CustomOrderDelta"]),
            "eval_sum_objective_delta": round_hundredths(delta_sums["ObjectiveDelta"]),
            "eval_top_affected_constraints": dict(
                sorted(constraint_hits.items(), key=lambda kv: kv[1], reverse=True)[:10]
            ),
        })
    else:
        record["warnings"].append("Missing candidate evaluation CSV")

    return record


def main() -> None:
    if not DIAGNOSTICS_DIR.is_dir():
        raise FileNotFoundError(f"Directory '{DIAGNOSTICS_DIR}' not found relative to current working directory.")

    run_dirs = sorted([p for p in DIAGNOSTICS_DIR.iterdir() if p.is_dir()])
    if not run_dirs:
        print(f"No run subdirectories found inside '{DIAGNOSTICS_DIR}'.")
        return

    all_records = [scrape_run(d) for d in run_dirs]

    # Save full structured JSON
    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(all_records, f, indent=2)

    # Flatten key columns into CSV
    flat_rows: list[dict[str, Any]] = []
    for rec in all_records:
        row: dict[str, Any] = {
            "run_folder": rec["run_folder"],
            "dataset_name": rec["dataset_name"],
            "timestamp": rec["timestamp"],
            "time_elapsed_minutes": rec["time_elapsed_minutes"],
            "final_objective_cost": rec["final_objective_cost"],
            "custom_penalty": rec["custom_penalty"],
            "total_candidates_generated": rec["total_candidates_generated"],
            "total_candidates_checked": rec["total_candidates_checked"],
            "total_candidate_eval_rows": rec["total_candidate_eval_rows"],
            "reasons_total_sum": rec["reasons_total_sum"],
        }
        for reason, stats in rec["candidate_reason_distribution"].items():
            row[f"reason_{reason}"] = stats["count"]
            row[f"reason_pct_{reason}"] = stats["share_of_reasons_pct"]

        for k, v in rec["cost_breakdown"].items():
            if not isinstance(v, dict):
                row[k] = v

        row["warnings"] = "; ".join(rec["warnings"])
        flat_rows.append(row)

    fieldnames: list[str] = []
    for r in flat_rows:
        for col in r.keys():
            if col not in fieldnames:
                fieldnames.append(col)

    with OUTPUT_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(flat_rows)

    print(f"Scraped {len(all_records)} run folder(s).")
    print(f"Wrote {OUTPUT_JSON} and {OUTPUT_CSV}")
    for rec in all_records:
        print(
            f" - {rec['run_folder']}: time={rec['time_elapsed_minutes']} min, "
            f"obj={rec['final_objective_cost']}, custom={rec['custom_penalty']}, "
            f"gen={rec['total_candidates_generated']}, checked={rec['total_candidates_checked']}, "
            f"reasons_sum={rec['reasons_total_sum']}"
        )


if __name__ == "__main__":
    main()