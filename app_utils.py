import json
import io
import copy
import os
import math
import datetime
from pathlib import Path
import streamlit as st
import pandas as pd
from app_data_process import *
from collections import defaultdict
from app_run_khe import *


def calculate_schedule_penalty(
    sc,
    verbose: bool = False,
    update_state: bool = False,
):
    hard_penalty = 0.0
    soft_penalty = 0.0
    constraint_penalties = {}

    for lesson in sc.lesson_list:
        lesson.total_custom_penalty = 0.0
        for slot, (duration, _) in lesson.assigned_slots_info.items():
            lesson.assigned_slots_info[slot] = (duration, 0.0)

    for constraint in sc.constraint_list:
        prev_penalty = constraint.latest_penalty

        penalty = constraint.get_deviation(sc, verbose=verbose, update_state=update_state)
        
        constraint_penalties[constraint.name] = penalty

        if update_state:
            constraint.latest_penalty = penalty
        
        if constraint.required:
            hard_penalty += penalty
        else:
            soft_penalty += penalty

    custom_sleep, custom_lunch, custom_order, consecutive_lessons_count = (
        get_custom_penalties(sc, verbose=verbose)
    )

    return (
        hard_penalty,
        soft_penalty,
        custom_sleep + custom_lunch,
        custom_order,
        constraint_penalties
    )

def get_custom_penalties(sc, verbose: bool = False) -> tuple[float, float, float, int]:
    log_path = Path("custom_penalty_debug.log")
    run_timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def log_line(msg: str) -> None:
        if not verbose:
            return
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"{msg}\n")
    try:
        total_sleep_pen = 0.0
        total_lunch_pen = 0.0
        order_penalty = 0.0
        consecutive_lessons = 0

        log_line(f"\n=== get_custom_penalties run @ {run_timestamp} (verbose={verbose}) ===")

        slot_debug_data = defaultdict(lambda: {
            "time_penalty": 0.0,
            "sleep_penalty": 0.0,
            "lunch_penalty": 0.0,
            "prev_lessons": [],
            "next_lessons": []
        })

        if not sc.sleep_penalty_by_lesson_period:
            sc.precompute_period_penalties()

        if not sc.combined_pair_cost:
            sc.precompute_pairwise_interference()

        for p in range(len(sc.ACTIVE_SCHEDULE)):
            for d in range(len(sc.ACTIVE_SCHEDULE[p])):
                if not sc.is_valid_slot(p, d):
                    continue
                time_slot1 = sc.tuple_to_slot[(p, d)]
                cell_lessons1 = sc.ACTIVE_SCHEDULE[p][d].lessons

                for l1 in cell_lessons1:
                    if not l1.students:
                        continue
                    if not l1.movable:
                        continue
                    sleep_penalty = sc.sleep_penalty_by_lesson_period[l1.name][p]
                    lunch_penalty = sc.lunch_penalty_by_lesson_period[l1.name][p]
                    time_penalty = sc.time_penalty_by_lesson_period[l1.name][p]

                    total_sleep_pen += sleep_penalty
                    total_lunch_pen += lunch_penalty
                    l1.total_custom_penalty += time_penalty

                    starting_time_slot1 = l1.slot_to_start[(time_slot1.period, time_slot1.day)]
                    duration, prev_penalty = l1.assigned_slots_info[starting_time_slot1] if starting_time_slot1 in l1.assigned_slots_info else (1, 0.0)
                    l1.assigned_slots_info[starting_time_slot1] = (duration, prev_penalty + time_penalty)

                    slot_debug_data[(l1.name, time_slot1)]["time_penalty"] += time_penalty
                    slot_debug_data[(l1.name, time_slot1)]["sleep_penalty"] += sleep_penalty
                    slot_debug_data[(l1.name, time_slot1)]["lunch_penalty"] += lunch_penalty

                    log_line(
                        f"[SLOT] P{p} D{d} | Lesson={l1.name} | students={len(l1.students)} | "
                        f"time_pen={time_penalty:.2f} (sleep={sleep_penalty:.2f}, lunch={lunch_penalty:.2f})"
                    )

                    if sc.is_valid_slot(p + 1, d):
                        time_slot2 = sc.tuple_to_slot[(p + 1, d)]
                        cell_lessons2 = sc.ACTIVE_SCHEDULE[p + 1][d].lessons
                        for l2 in cell_lessons2:
                            if l1 == l2:
                                continue
                            if not l2.movable: 
                                continue

                            overlap = l1.students.intersection(l2.students)
                            overlap_count = len(overlap)

                            if overlap_count == 0:
                                continue

                            starting_time_slot2 = l2.slot_to_start[(time_slot2.period, time_slot2.day)]

                            pair_penalty = 0.0
                            if l1.name in sc.combined_pair_cost and l2.name in sc.combined_pair_cost[l1.name]:
                                pair_penalty = sc.combined_pair_cost[l1.name][l2.name]
                                
                            order_penalty += pair_penalty
                            consecutive_lessons += 1

                            l1.total_custom_penalty += pair_penalty

                            duration, prev_penalty = l1.assigned_slots_info[starting_time_slot1] if starting_time_slot1 in l1.assigned_slots_info else (1, 0.0)
                            l1.assigned_slots_info[starting_time_slot1] = (duration, prev_penalty + pair_penalty)

                            duration, prev_penalty = l2.assigned_slots_info[starting_time_slot2] if starting_time_slot2 in l2.assigned_slots_info else (1, 0.0)
                            l2.assigned_slots_info[starting_time_slot2] = (duration, prev_penalty + pair_penalty)

                            slot_debug_data[(l1.name, time_slot1)]["next_lessons"].append({
                                "name": l2.name, "penalty": pair_penalty, "overlap": overlap_count
                            })
                            slot_debug_data[(l2.name, time_slot2)]["prev_lessons"].append({
                                "name": l1.name, "penalty": pair_penalty, "overlap": overlap_count
                            })

                            log_line(
                                f"  [PAIR] P{p}->P{p+1} D{d} | {l1.name} -> {l2.name} | "
                                f"overlap={overlap_count} | pair_penalty={pair_penalty:.2f} | "
                                f"running_order_pen={order_penalty:.2f}"
                            )

        log_line(
            f"=== SUMMARY | sleep={total_sleep_pen:.2f}, lunch={total_lunch_pen:.2f}, "
            f"order={order_penalty:.2f}, consecutive_pairs={consecutive_lessons} ==="
        )

        if verbose:
            debug_records = []

            for lesson in sc.lesson_list:
                lesson_name = lesson.name

                for (p, d), (duration, _) in lesson.assigned_slots_info.items():
                    time_slot = sc.tuple_to_slot[(p, d)]
                    slot_info = slot_debug_data[(lesson_name, time_slot)] if (lesson_name, time_slot) in slot_debug_data else {
                        "time_penalty": 0.0, "sleep_penalty": 0.0, "lunch_penalty": 0.0, "prev_lessons": [], "next_lessons": []
                    }

                    t_pen = slot_info["time_penalty"]
                    s_pen = slot_info["sleep_penalty"]
                    l_pen = slot_info["lunch_penalty"]
                    prev_list = slot_info["prev_lessons"]
                    next_list = slot_info["next_lessons"]

                    if prev_list:
                        lesson_before_str = ", ".join([x["name"] for x in prev_list])
                        order_pen_before = sum(x["penalty"] for x in prev_list)
                        overlap_before_str = ", ".join([f'{x["name"]} ({x["overlap"]} students)' for x in prev_list])
                    else:
                        lesson_before_str = "None"
                        order_pen_before = 0.0
                        overlap_before_str = "None"

                    if next_list:
                        lesson_after_str = ", ".join([x["name"] for x in next_list])
                        order_pen_after = sum(x["penalty"] for x in next_list)
                        overlap_after_str = ", ".join([f'{x["name"]} ({x["overlap"]} students)' for x in next_list])
                    else:
                        lesson_after_str = "None"
                        order_pen_after = 0.0
                        overlap_after_str = "None"

                    if p == sc.lunch_period:
                        lunch_context = "During Lunch"
                    elif abs(p - sc.lunch_period) == 1:
                        lunch_context = "Adjacent to Lunch"
                    else:
                        lunch_context = f"{abs(p - sc.lunch_period)} periods away"

                    def parse_start_time(time_str: str) -> datetime:
                        start_str = time_str.split('-')[0].strip()
                        return datetime.strptime(start_str, "%H:%M")

                    time_p = parse_start_time(sc.period_to_time[p])
                    time_lunch = parse_start_time(sc.period_to_time[sc.lunch_period])

                    hrs_since_peak = (time_p - time_lunch).total_seconds() / 3600.0

                    total_slot_penalty = t_pen + order_pen_before + order_pen_after

                    debug_records.append({
                        "Lesson": lesson_name,
                        "Slot (P, D)": f"P{p} : D{d}",
                        "Duration": duration,
                        "Time Penalty": t_pen,
                        "Sleep Penalty": s_pen,
                        "Lunch Penalty": l_pen,
                        "Lesson Before": lesson_before_str,
                        "Order Penalty (Before)": order_pen_before,
                        "Overlap Before": overlap_before_str,
                        "Lesson After": lesson_after_str,
                        "Order Penalty (After)": order_pen_after,
                        "Overlap After": overlap_after_str,
                        "Lunch Context": lunch_context,
                        "Hrs Since Peak": hrs_since_peak,
                        "Total Custom Penalty": total_slot_penalty
                    })

            if debug_records:
                df_debug = pd.DataFrame(debug_records).sort_values(
                    by=["Total Custom Penalty", "Time Penalty", "Order Penalty (Before)", "Order Penalty (After)", "Lesson"],
                    ascending=[False, False, False, False, True]
                )

                with st.expander("Advanced Debug: Detailed Lesson-Slot Custom Penalty Breakout", expanded=True):
                    st.dataframe(
                        df_debug,
                        width='stretch',
                        column_config={
                            "Time Penalty": st.column_config.NumberColumn(format="%.2f"),
                            "Sleep Penalty": st.column_config.NumberColumn(format="%.2f"),
                            "Lunch Penalty": st.column_config.NumberColumn(format="%.2f"),
                            "Order Penalty (Before)": st.column_config.NumberColumn(format="%.2f"),
                            "Order Penalty (After)": st.column_config.NumberColumn(format="%.2f"),
                            "Total Custom Penalty": st.column_config.NumberColumn(format="%.2f"),
                        }
                    )
            else:
                st.info("No assigned slots found for debugging penalties.")

        return total_sleep_pen, total_lunch_pen, order_penalty, consecutive_lessons
    except Exception as e:
        log_line(f"[ERROR] {e}")
        st.error(f"Error executing get_custom_penalties: {e}")
        raise e
    
def parse_solution(sc, sol_file):
    sc.reset_objects()
    st.write("parse")
    if isinstance(sol_file, pd.DataFrame):
        read_solution_df(sol_file, sc)
    else:
        read_solution_custom(sol_file, sc)        
    if sc.start_snapshot is not None:
        sc.apply_snapshot(apply_origin=True)
        clash_results = sc.get_master_clash_report()
        # Kept for side-effects (updates constraint.latest_penalty and lesson.total_custom_penalty)
        calculate_schedule_penalty(
            sc, verbose=False, update_state=True
        )
    else:        
        st.error("no snapshot to apply")
        raise ValueError
    return clash_results

def restore_lesson_assignment(
    sc,
    lesson_a: Lesson,
    slots_a: dict,
    lesson_b: Lesson | None = None,
    slots_b: dict | None = None,
):
    sc.clear_lesson_info(lesson_a)
    sc.assign_lesson(lesson_a, slots_a)

    if lesson_b is not None and slots_b is not None:
        sc.clear_lesson_info(lesson_b)
        sc.assign_lesson(lesson_b, slots_b)

def apply_transition(sc, mode: str,
                     lesson_a: Lesson,
                     old_slot: TimeSlot,
                     new_slot: TimeSlot,
                     lesson_b: Lesson | None = None,
                     update_slot_set=False):
    old_tuple = (old_slot.period, old_slot.day)
    new_tuple = (new_slot.period, new_slot.day)
    duration = lesson_a.assigned_slots_info[old_tuple][0]

    info_a = lesson_a.assigned_slots_info[old_tuple]
    new_slot_tuples_a_info = lesson_a.assigned_slots_info.copy()
    del new_slot_tuples_a_info[old_tuple]
    new_slot_tuples_a_info[new_tuple] = info_a

    if mode == "swap":
        if lesson_b is None:
            raise ValueError("Swap mode requires lesson_b.")
        if update_slot_set:
            sc.swap_slots_set.remove((lesson_a, old_tuple, duration))
            sc.swap_slots_set.remove((lesson_b, new_tuple, duration))

        info_b = lesson_b.assigned_slots_info[new_tuple]
        new_slot_tuples_b_info = lesson_b.assigned_slots_info.copy()
        del new_slot_tuples_b_info[new_tuple]
        new_slot_tuples_b_info[old_tuple] = info_b

        sc.clear_lesson_info(lesson_a)
        sc.clear_lesson_info(lesson_b)
        sc.assign_lesson(lesson_a, new_slot_tuples_a_info)
        sc.assign_lesson(lesson_b, new_slot_tuples_b_info)

        if update_slot_set:
            sc.swap_slots_set.add((lesson_a, new_tuple, duration))
            sc.swap_slots_set.add((lesson_b, old_tuple, duration))
    elif mode in ("shift"):
        if update_slot_set:
            sc.swap_slots_set.remove((lesson_a, old_tuple, duration))
        sc.clear_lesson_info(lesson_a)
        sc.assign_lesson(lesson_a, new_slot_tuples_a_info)
        if update_slot_set:
            sc.swap_slots_set.add((lesson_a, new_tuple, duration))
    else:
        raise ValueError(f"Invalid operation: {mode!r}")



def get_iterations(starting_temp, ending_temp, cooling_rate, max_attempts):
    """
        since T end / T start = cool_rate ^ t, we can solve for t to get
        t = ln(T end / T start) / ln(cool_rate)
    """
    
    attempts_by_cooling = math.log(ending_temp / starting_temp) / math.log(cooling_rate)
    
    return min(max_attempts, math.ceil(attempts_by_cooling))

def load_default_json_template(path):
    if not os.path.exists(path):
        return
    with open(path, "r") as f:
        return json.load(f)

DEFAULT_CONSTRAINTS = [
    {
        "Name": "AvoidClashesConstraintStudentDefault",
        "Type": "AvoidClashes",
        "Weight": 100,
        "Required": True,  
        "CostFunction": "Linear",  
        "AppliesTo": {"Resources": ["all_students"]},
    },
    {   
        "Name": "AvoidClashesConstraintTeacherDefault",
        "Type": "AvoidClashes",
        "Weight": 1000,
        "Required": True,  
        "CostFunction": "Linear",
        "AppliesTo": {"Resources": ["all_teachers"]},
    },
    {
        "Name": "SplitEventsConstraintDefault",
        "Type": "SplitEvents",
        "Weight": 500,
        "Required": False,
        "CostFunction": "Linear",
        "AppliesTo": {"Events": ["all_lessons"]},
        "MinimumDuration": 1,
        "MaximumDuration": 1,
        "MinimumAmount": 1,
        "MaximumAmount": 2,
    },
    {
        "Name": "SpreadEventsConstraintDefault",
        "Type": "SpreadEvents",
        "Weight": 100,
        "Required": False,
        "CostFunction": "Linear",
        "AppliesTo": {"EventGroups": ["all_lessons"]},
        "TimeGroups": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "Minimum": 0,
        "Maximum": 1,
    },
    {
        "Name": "LimitIdleConstraintDefault",
        "Type": "LimitIdleTimes",
        "Weight": 10,
        "Required": False,
        "CostFunction": "Linear",
        "AppliesTo": {"Resources": ["all_students"]},
        "TimeGroups": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "Minimum": 0,
        "Maximum": 2,
    },
    {
        "Name": "LimitBusyConstraintDefault",
        "Type": "LimitBusyTimes",
        "Weight": 10,
        "Required": False,
        "CostFunction": "Linear",
        "AppliesTo": {"Resources": ["all_students", "all_teachers"]},
        "TimeGroups": ["Mon", "Tue", "Wed", "Thu", "Fri"],
        "Minimum": 1,
        "Maximum": 8,
    },
]


CONSTRAINT_TYPE_TO_INFO = {
    "AvoidClashes": "Ensures specified resources (e.g. teachers/students) are not scheduled for multiple events at the same time.",
    "AvoidUnavailableTimes": "Prevents assigning events to resources during times when they are unavailable.",
    "LimitIdleTimes": "Restricts the maximum/minimum number of idle periods (gaps) a resource can have in a day.",
    "LimitBusyTimes": "Restricts the total number of busy periods (lessons) a resource can have in a day.",
    "PreferTimes": "Encourages assigning events to specific preferred time slots.",
    "SpreadEvents": "Spreads out events evenly across days or time groups to prevent clustering.",
    "SplitEvents": "Controls how multi-period events can be split into duration chunks across the schedule."
}

CONSTRAINT_TYPE_TO_FIELDS = {
    "AvoidClashes": ["AppliesTo Resources"],
    "AvoidUnavailableTimes": ["AppliesTo Resources", "Times"],
    "LimitIdleTimes": ["AppliesTo Resources", "Time Groups", "MinMax Times"],
    "LimitBusyTimes": ["AppliesTo Resources", "Time Groups", "MinMax Times"],
    "PreferTimes": ["AppliesTo Events", "Times", "Focus on Duration"],
    "SpreadEvents": ["AppliesTo Event Groups", "Time Groups"],
    "SplitEvents": [
        "AppliesTo Events",
        "MinMax Duration",
        "MinMax Amount",
    ],
}

def get_dataframes() -> list[pd.DataFrame]:
    # Inline default single-file sample loading
    sample_file_path = os.path.join(
        os.path.dirname(__file__), "sample_data", "template-lesson_info.csv"
    )

    default_csv = ""
    default_df = pd.DataFrame(
        columns=["Name", "Duration", "Teacher(s)", "Students"]
    )

    if os.path.exists(sample_file_path):
        try:
            with open(sample_file_path, "r", encoding="utf-8") as f:
                default_csv = f.read()
            if default_csv.strip():
                default_df = pd.read_csv(io.StringIO(default_csv))
        except Exception as e:
            st.warning(f"Could not load sample data file natively: {e}")

    input_method = st.radio(
        "📥 Select Input Method",
        options=[
            "📊 Upload Excel",
            "📁 Upload CSV",
            "✍️ Edit Table",
            "📋 Paste Raw Text",
        ],
        horizontal=True,
        key="global_single_input_method",
    )
    if input_method in ["📊 Upload Excel", "📁 Upload CSV"]:
        st.markdown(
            "Required Columns: **Name** (or Lesson), **Duration**, **Teacher(s)**, **Students**"
        )

    df_raw = None

    if input_method == "📊 Upload Excel":
        uploaded_excel = st.file_uploader(
            "Upload Schedule Spreadsheet (.xlsx)",
            type=["xlsx", "xls"],
            key="master_excel_uploader",
        )
        if uploaded_excel is not None:
            df_raw = pd.read_excel(uploaded_excel)

    elif input_method == "📁 Upload CSV":
        uploaded_file = st.file_uploader(
            "Upload Schedule CSV (.csv)",
            type=["csv"],
            key="master_csv_uploader",
        )
        if uploaded_file is not None:
            df_raw = pd.read_csv(uploaded_file)

    elif input_method == "✍️ Edit Table":
        df_raw = st.data_editor(
            default_df, num_rows="dynamic", key="master_editor"
        )

    elif input_method == "📋 Paste Raw Text":
        text_data = st.text_area(
            "Paste CSV string for Master Schedule:",
            value=default_csv,
            height=150,
            key="master_text",
        )
        if text_data.strip():
            try:
                df_raw = pd.read_csv(io.StringIO(text_data.strip()))
            except Exception as e:
                st.error(f"Failed to parse pasted text into CSV format: {e}")

    if df_raw is None or df_raw.empty:
        st.info("⏳ Waiting for schedule input file...")
        return []

    # Standardize flexible column names
    col_map = {}
    for col in df_raw.columns:
        c_lower = str(col).strip().lower()
        if c_lower in ["lesson", "lessons", "name"]:
            col_map[col] = "Name"
        elif c_lower in ["duration", "length"]:
            col_map[col] = "Duration"
        elif c_lower in ["teacher", "teachers", "teacher(s)"]:
            col_map[col] = "Teacher(s)"
        elif c_lower in ["student", "students", "student(s)"]:
            col_map[col] = "Students"

    df_raw = df_raw.rename(columns=col_map)

    # Validate required columns
    required = ["Name", "Duration", "Teacher(s)", "Students"]
    missing = [c for c in required if c not in df_raw.columns]
    if missing:
        st.error(
            f"⚠️ Missing required columns in input file: {', '.join(missing)}"
        )
        return []

    # 1. Build Lessons DataFrame
    lessons_df = df_raw.copy()
    lessons_df["Groups"] = ""

    # Helper function to parse multiple names separated by commas, semicolons, or exponent signs
    def parse_items(val):
        if pd.isna(val):
            return []
        s = str(val).replace(";", ",").replace("^", ",")
        return [item.strip() for item in s.split(",") if item.strip()]

    # Helper function to derive Teachers or Students DataFrames
    def build_entity_df(entity_col: str) -> pd.DataFrame:
        mapping = {}
        for _, row in lessons_df.iterrows():
            lesson_name = str(row["Name"]).strip()
            entities = parse_items(row.get(entity_col, ""))
            for entity in entities:
                if entity not in mapping:
                    mapping[entity] = []
                if lesson_name and lesson_name not in mapping[entity]:
                    mapping[entity].append(lesson_name)

        rows = []
        for entity, class_list in mapping.items():
            rows.append(
                {
                    "Name": entity,
                    "Class": class_list,
                    "Groups": "",
                }
            )

        return (
            pd.DataFrame(rows)
            if rows
            else pd.DataFrame(columns=["Name", "Class", "Groups"])
        )

    # 2 & 3. Auto-generate Students and Teachers DataFrames
    students_df = build_entity_df("Students")
    teachers_df = build_entity_df("Teacher(s)")

    st.success("✅ Master schedule loaded and entity files auto-generated!")
    return [lessons_df, students_df, teachers_df]

def process_time_data(ss):
    if ss.get('sc') is None:
        success, sc = apply_time_data(ss['time_data'])
        if success:
            ss['time_configured'] = True
            ss['sc'] = sc
            st.toast("✅ Time information configured!")
            with st.expander("🔍 Preview JSON File (Adv.)"):
                st.json(ss['time_data'])
        else:
            ss['time_configured'] = False
            st.error("Failed to process time configuration format.")
    else:
        ss['time_configured'] = True  
       
def render_constraint_builder(ss):
    # 1. Initialize constraint_default with DEFAULT_CONSTRAINTS if empty or uninitialized
    if not ss.get('constraint_default'):
        ss['constraint_default'] = copy.deepcopy(DEFAULT_CONSTRAINTS)


    # 2. Extract resource lists safely
    teachers = ss['teacher_data']["Name"].dropna().tolist() if ss.get('teacher_data') is not None and "Name" in ss['teacher_data'] else []
    students = ss['student_data']["Name"].dropna().tolist() if ss.get('student_data') is not None and "Name" in ss['student_data'] else []
    lessons = ss['lesson_data']["Name"].dropna().tolist() if ss.get('lesson_data') is not None and "Name" in ss['lesson_data'] else []
  
    st.subheader("Manage Constraints")
    st.info("""
            You can declare additional rules here.
            
            If you have many constraints, you may find it helpful to 
            group certain people or lessons. Click the dropdown below to 
            configure groups.
            
            Common rules are shown below. Open the "Advanced" tab 
            for more options.

            When finished, click "Confirm Constraints".
            """)
    
    # Ensure widget keys exist in session state before widget instantiation
    if "cfg_group_type" not in ss:
        ss["cfg_group_type"] = "People"

    current_ui_type = ss["cfg_group_type"]
    current_g_type = {"People": "ResourceGroup", "Lessons": "EventGroup", "Times": "TimeGroup"}[current_ui_type]

    if "cfg_group_name" not in ss:
        ss["cfg_group_name"] = f"{current_g_type[:3]}Group_{len(ss['temp_groups'][current_g_type])}"

    if "cfg_group_apply_to" not in ss:
        ss["cfg_group_apply_to"] = []

    # ==============================================================================
    # CALLBACK FUNCTIONS (Executed BEFORE widget instantiation on rerun)
    # ==============================================================================
    def add_temp_group():
        ui_type = ss.get("cfg_group_type", "People")
        g_type = {"People": "ResourceGroup", "Lessons": "EventGroup", "Times": "TimeGroup"}[ui_type]
        g_name = ss.get("cfg_group_name", "")
        g_apply = ss.get("cfg_group_apply_to", [])

        if not g_name or not g_apply:
            ss["group_toast"] = ("warning", "Please fill in all fields (Group Name & Apply To).")
            return
        
        if g_name in ss['group_name_set']:
            ss["group_toast"] = ("warning", "A group with this name already exists.")
            return

        ss['group_name_set'].add(g_name)
        ss['temp_groups'][g_type].append((g_name, g_apply))
        
        ss["cfg_group_name"] = f"{g_type[:3]}Group_{len(ss['temp_groups'][g_type])}"
        ss["cfg_group_apply_to"] = []
        ss["group_toast"] = ("success", "✅ Group added!")

    def on_group_type_change():
        ss["cfg_group_apply_to"] = []
        ui_type = ss["cfg_group_type"]
        g_type = {"People": "ResourceGroup", "Lessons": "EventGroup", "Times": "TimeGroup"}[ui_type]
        ss["cfg_group_name"] = f"{g_type[:3]}Group_{len(ss['temp_groups'][g_type])}"

    def confirm_all_groups():
        for g_type in ss['temp_groups']:
            for g_name, g_apply in ss['temp_groups'][g_type]:
                ss["custom_groups"][g_type].append((g_name, g_apply))
        add_groups_to_data(
            ss["custom_groups"], 
            ss['time_data'], 
            ss['lesson_data'], 
            ss['student_data'], 
            ss['teacher_data']
        )
        ss["group_toast"] = ("success", "Groups successfully applied!")

    # Display feedback toast if set during callback execution
    if "group_toast" in ss and ss["group_toast"]:
        toast_type, toast_msg = ss.pop("group_toast")
        if toast_type == "success":
            st.toast(toast_msg)
        else:
            st.warning(toast_msg)

    # ==============================================================================
    # UI RENDER SECTION
    # ==============================================================================
    with st.expander("Configure Groups", expanded=False):
        col_type, col_name, col_apply_to, col_group = st.columns(
            [2, 2, 3, 1.5],
            vertical_alignment="bottom"
        )

        with col_type:
            st.selectbox(
                "Select Group Type",
                options=["People", "Lessons", "Times"],
                key="cfg_group_type",
                on_change=on_group_type_change
            )

        group_type = {
            "People": "ResourceGroup",
            "Lessons": "EventGroup",
            "Times": "TimeGroup"
        }[ss["cfg_group_type"]]

        with col_name:
            st.text_input(
                "Group Name", 
                key="cfg_group_name"
            )

        apply_options = ss['custom_groups'][group_type][0][1]

        with col_apply_to:
            st.multiselect(
                "Select Apply To", 
                options=apply_options,
                key="cfg_group_apply_to"
            )

        with col_group:
            st.button(
                "Confirm", 
                type="primary", 
                width='stretch', 
                key="btn_confirm_group",
                on_click=add_temp_group
            )

        # Display active temporary groups
        st.markdown("---")
        indices_to_delete = None
        target_group_type = None

        for g_type in ss['temp_groups']:
            for idx, g_info in enumerate(ss['temp_groups'][g_type]):
                g_name, g_apply = g_info
                c_txt, c_btn = st.columns([5, 1])
                with c_txt:
                    st.write(f"`[{g_type}]` **{g_name}**: {', '.join(g_apply)}")
                with c_btn:
                    if st.button("Delete", key=f"del_temp_{g_type}_{idx}", width='stretch'):
                        indices_to_delete = idx
                        target_group_type = g_type

        if indices_to_delete is not None and target_group_type is not None:
            ss['temp_groups'][target_group_type].pop(indices_to_delete)
            st.rerun()

        st.button(
            "Confirm All Groups", 
            type='primary', 
            width='stretch', 
            key="btn_confirm_all_groups",
            on_click=confirm_all_groups
        )

    st.divider()

    st.checkbox("Prevent Teacher Conflicts", value=True)
    st.checkbox("Prevent Student Conflicts", value=True)
    st.checkbox("Spread lessons evenly across days", value=True)
    st.checkbox("""Limit idle time for students per day
                (empty slots between the first and last class)""", value=True)

    with st.expander("Configure Custom Rules (Adv.)", expanded=False):
        # ==============================================================================
        # MANAGE CONSTRAINTS SECTION
        # ==============================================================================
        indices_to_remove = []
        for idx, c in enumerate(ss['constraint_default']):
            c["Name"] = c.get("Name", f"Constraint_{idx + 1}")
            c["CostFunction"] = c.get("CostFunction", "Quadratic")

            col_type, col_weight, col_req, col_del = st.columns(
                [2, 1.5, 0.8, 0.5],
                vertical_alignment="bottom"              
            )

            with col_type:
                constraint_types = list(CONSTRAINT_TYPE_TO_INFO.keys())
                curr_idx = None
                if c["Type"] in CONSTRAINT_TYPE_TO_INFO.keys():
                    curr_idx = constraint_types.index(c["Type"])
                    
                c_info = CONSTRAINT_TYPE_TO_INFO.get(c["Type"], "Select constraint type.")

                c["Type"] = st.selectbox(
                    "Type",
                    options=constraint_types,
                    index=curr_idx,
                    help=c_info,
                    key=f"c_type_{idx}"
                )

            with col_req:
                c["Required"] = st.toggle(
                    "Required", value=c.get("Required", True), key=f"c_req_{idx}"
                )

            with col_weight:
                c["Weight"] = st.number_input(
                    "Weight",
                    min_value=1,
                    max_value=1000,
                    value=int(c.get("Weight", 1000)),
                    step=10,
                    key=f"c_weight_{idx}",
                )

            with col_del:
                st.write("")
                st.write("")
                if st.button("🗑️", key=f"c_del_{idx}"):
                    indices_to_remove.append(idx)

            # Dynamic Field Row
            c_type = c.get("Type")
            if c_type in CONSTRAINT_TYPE_TO_FIELDS:
                possible_fields = CONSTRAINT_TYPE_TO_FIELDS[c_type]
                dynamic_cols = st.columns(len(possible_fields))

                for field_idx, field in enumerate(possible_fields):
                    with dynamic_cols[field_idx]:
                        if "AppliesTo" in field:
                            options = []
                            if "Resources" in field:
                                groups = [g[0] for g in ss['custom_groups']["ResourceGroup"]]
                                options = groups + teachers + students
                            elif "Event Groups" in field or "EventGroups" in field:
                                options = [g[0] for g in ss['custom_groups']["EventGroup"]]
                            elif "Events" in field:
                                groups = [g[0] for g in ss['custom_groups']["EventGroup"]]
                                options = groups + lessons

                            apply_type_display = field.replace("AppliesTo", "").strip()
                            apply_type = apply_type_display.replace(" ", "")

                            if not isinstance(c.get("AppliesTo"), dict):
                                if isinstance(c.get("AppliesTo"), list):
                                    c["AppliesTo"] = {apply_type: c["AppliesTo"]}
                                else:
                                    c["AppliesTo"] = {}

                            current_defaults = [val for val in c["AppliesTo"].get(apply_type, []) if val in options]
                            multiselect_str = f"Select {apply_type_display} to Apply:"

                            c["AppliesTo"][apply_type] = st.multiselect(
                                multiselect_str,
                                options=options,
                                default=current_defaults,
                                key=f"c_{field}_{idx}",
                            )

                        elif "MinMax" in field:
                            stripped_field = field.replace("MinMax", "").replace("Times", "").strip()
                            label = f"Select range for {stripped_field}".strip() if stripped_field else "Select range"
                            
                            max_value = 20
                            if "Duration" in field or "Amount" in field:
                                max_value = max(ss['lesson_data']["Duration"])
                            else:
                                max_value = len(ss['sc'].period_to_time)
                                
                            start_val, end_val = st.slider(
                                label,
                                min_value=0,
                                max_value=max_value,
                                value=(int(c.get(f"Minimum{stripped_field}", 0)), int(c.get(f"Maximum{stripped_field}", max_value))),
                                step=1,
                                key=f"c_slider_{field}_{idx}",
                            )
                            c[f"Minimum{stripped_field}"] = start_val
                            c[f"Maximum{stripped_field}"] = end_val
                        
                        elif "Time" in field:
                            options = [g[0] for g in ss['custom_groups']["TimeGroup"]]
                            if ss.get('sc') and field == "Times":
                                options.extend(list(ss['sc'].ui_label_to_id.keys()))

                            key_name = "TimeGroups" if "Group" in field else "Times"
                            current_tg = c.get(key_name, c.get(field, []))
                            tg_defaults = [tg for tg in current_tg if tg in options]

                            c[key_name]= st.multiselect(
                                field,
                                options=options,
                                default=tg_defaults,
                                key=f"c_{field}_{idx}",
                            )
                            
                            if key_name == "Times":
                                c[field] = [ss['sc'].ui_label_to_id[tg] for tg in c[key_name]]
                            
                        
                        else:
                            c[field] = st.number_input(
                                field,
                                min_value=0,
                                value=int(c.get(field, 0)),
                                step=1,
                                key=f"c_{field}_{idx}",
                            )
                
                st.divider()

        # Remove marked items
        if indices_to_remove:
            for idx in sorted(indices_to_remove, reverse=True):
                ss['constraint_default'].pop(idx)
            st.rerun()

        # Constraint Actions
        if st.button("➕ Add New Constraint", type='secondary', width='stretch'):
            ss['constraint_default'].append({
                "Name": f"Constraint_{len(ss['constraint_default']) + 1}",
                "Type": None,
                "Weight": 1,
                "Required": True,
                "AppliesTo": {}
            })
            st.rerun()

    if st.button("Apply Constraints", type="primary", width='stretch'):
        formatted_json = {}
        for item in ss['constraint_default']:
            c_type = item.get("Type")
            if c_type not in formatted_json:
                formatted_json[c_type] = []

            constraint = {
                "Name": item["Name"],
                "Required": item["Required"],
                "Weight": str(item["Weight"]),
                "CostFunction": item["CostFunction"]
            }

            constraint["AppliesTo"] = []
            applies_dict = item.get("AppliesTo", {})
            if isinstance(applies_dict, list):
                applies_dict = {"Resources": applies_dict}
            for apply_type, values in applies_dict.items():
                constraint["AppliesTo"].append({
                    "type": apply_type,
                    "values": values,
                })
            
            additional_fields = ["Times", "TimeGroups", "Minimum", "Maximum", "MinimumAmount", "MaximumAmount", "MinimumDuration", "MaximumDuration"]
            
            for field in additional_fields:
                if field in item.keys():
                    constraint[field] = item[field]

            formatted_json[c_type].append(constraint)            

        with st.expander("🔍 Preview JSON File (Adv.)"):
            st.json(formatted_json)
    
        return formatted_json
    return None
 
def add_groups_to_data(custom_groups: dict, time_data: dict, lesson_df: pd.DataFrame, student_df: pd.DataFrame, teacher_df: pd.DataFrame):
    # 1. Update Time Groups
    time_data["time_groups"] = []
    for group_name, group_apply in custom_groups.get("TimeGroup", []):
        time_data["time_groups"].append({group_name: group_apply})

    # 2. Update Event Groups in lesson_df
    for group_name, group_apply_to in custom_groups.get("EventGroup", []):        
        for event in group_apply_to:
            mask = lesson_df["Name"] == event
            if mask.any():
                current_val = lesson_df.loc[mask, "Groups"].fillna("").astype(str).values[0]
                new_val = f"{current_val}^{group_name}" if current_val else group_name
                lesson_df.loc[mask, "Groups"] = new_val

    # 3. Update Resource Groups in student_df and teacher_df
    for group_name, group_apply_to in custom_groups.get("ResourceGroup", []):
        for person_name in group_apply_to:
            s_mask = student_df["Name"] == person_name
            t_mask = teacher_df["Name"] == person_name

            if s_mask.any():
                current_val = student_df.loc[s_mask, "Groups"].fillna("").astype(str).values[0]
                new_val = f"{current_val}^{group_name}" if current_val else group_name
                student_df.loc[s_mask, "Groups"] = new_val
            elif t_mask.any():
                current_val = teacher_df.loc[t_mask, "Groups"].fillna("").astype(str).values[0]
                new_val = f"{current_val}^{group_name}" if current_val else group_name
                teacher_df.loc[t_mask, "Groups"] = new_val
