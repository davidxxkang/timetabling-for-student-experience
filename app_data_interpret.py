import numpy as np
import pandas as pd
import json
from pathlib import Path

FOLDER_PATH = Path("")
OUTPUT_FILE = "app_summary.csv"

def get_summary():
    rows = []
    for f in FOLDER_PATH.rglob("transition_data.csv"):
        df = pd.read_csv(f)
        obj = pd.to_numeric(df["ObjectiveDelta"], errors="coerce")
        
        empty_mask = df["AffectedConstraints"].isna() | df["AffectedConstraints"].astype(str).str.strip().isin(["", "[]", "nan"])
        
        summary_path = f.with_name("diagnostic_summary.json")  
        
        with summary_path.open("r", encoding="utf-8") as jf:
            summary = json.load(jf)
        time_elapsed = summary.get("time_elapsed_seconds")
        final_custom_cost = summary.get("ending_custom_penalty")  # Or "ending_weighted_objective_penalty"
        final_obj_cost = summary.get("ending_weighted_objective_penalty")  # Or "ending_custom_penalty"
        total_candidates = summary.get("total_candidates_generated")
        curr_dict = {
            "file_path": str(f),
            "time_elapsed": time_elapsed,
            "final_obj_cost": final_obj_cost,
            "final_custom_cost": final_custom_cost,
            "total_candidates": total_candidates,
            "improvement": (obj < 0).sum(),
            "neutral_move": (obj == 0).sum(),
            "constraint_affected_empty": empty_mask.sum(),
            "worsens_penalty": (obj > 0).sum(),
            "swap_DisjointPeople": 0,
            "swap_XHSTT-Constraint": 0,
            "swap_DurationMismatch": 0,
            "swap_SlotConflict": 0,
            "swap_accepted": 0,
            "shift_XHSTT-Constraint": 0,
            "shift_SlotConflict": 0,
            "shift_InvalidBounds": 0,
            "shift_SelfCollision": 0,
            "shift_accepted": 0,
            "shift_TabuList": 0,
            "swap_TabuList": 0,
            "swap_SelfCollision": 0
        }
        candidate_path = f.with_name("candidate_data.json")
        with candidate_path.open("r", encoding="utf-8") as cf:
            summary = json.load(cf)
            for k, v in summary.items():
                if k in curr_dict:
                    curr_dict[k] = v  
                else: 
                    if "shift" in k:
                        curr_dict["shift_XHSTT-Constraint"] += v  
                    if "swap" in k:
                        curr_dict["swap_XHSTT-Constraint"] += v
        rows.append(curr_dict)
    print("Done")
    df = pd.DataFrame(rows)
    df = df.sort_values("file_path").reset_index(drop=True)
    df.to_csv(OUTPUT_FILE, index=False)
    
def get_improvement_info():
    root = Path("diagnostics/_Main_Results/Italy")
    results_list = []
    for folder in root.rglob("*Italy_Main_BI*"):
        transition_file = folder / "iteration_data.csv"
        if transition_file.exists():
            df = pd.read_csv(transition_file)
            df = df.iloc[1:]
            results = [(0, 0, 0)] * (len(df) // 200)
            
            for i in range(len(results)):
                accepted_improve = 0
                accepted_neutral = 0
                rejected_worsen = 0
                for j in range(200):    
                    if df['Status'].iloc[i * 200 + j] == "Accept + Global Improvement":
                        accepted_improve += 1
                    elif df['Status'].iloc[i * 200 + j] == "Accepted Neutral Move":
                        accepted_neutral += 1
                    elif df['Status'].iloc[i * 200 + j] == "Soft/Custom Worsened":
                        rejected_worsen += 1
                
                num = (accepted_improve / 2, accepted_neutral / 2, rejected_worsen / 2)
                results[i] = num
            results_list.append(results)
    average_results = [(round(x, 3), round(y, 3), round(z, 3)) for x, y, z in np.mean(results_list, axis=0).tolist()]
    print(average_results)
    
get_improvement_info()
