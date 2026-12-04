import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import traceback
import os
import io
import json
import zipfile
import time as time_lib
from pathlib import Path
from app_data_process import *
from app_convert_xhstt import *
from app_generation import *
from app_scheduler import Scheduler
from app_utils import *
from datetime import datetime, time, timedelta
from code_editor import code_editor
import altair as alt

ss = st.session_state

defaults = {
    'sample_dataset': None,
    'current_sample_dataset': None,
    'XHSTT_FILE': None,
    'time_data': None,
    'lesson_data': None,
    'student_data': None,
    'teacher_data': None,
    'lesson_traits_data': None,
    'constraint_data': {},
    'time_configured': False,
    'lesson_people_configured': False,
    'custom_groups': {},
    'data_valid': False,
    'sc': None,
    'group_name_set': set(),
    'lesson_list': [],
    'student_list': [],
    'teacher_list': [],
    'student_map': {},
    'teacher_map': {},
    'lesson_map': {},
    'constraint_list': [],
    'khe_max_time': 1200,
    'khe_threads': 4,
    'schedule_loaded': False,
    'solution_parsed': False,
    'postprocessing_done': False,
    'solution_file': "",
    'clash_info': None,
    'schedule_type': "Student",
    'iteration_data': None,
    'transition_data': None,
    'candidate_data': None,
    'saved_day_counts': None,
    'saved_period_df': None,
    'auto_jump_tabs': True,
    'elapsed_time': 0.0,
    'last_run_options': None,
    'last_diagnostic_dir': None,
}

for key, value in defaults.items():
    if key not in ss:
        ss[key] = value


def save_optimization_diagnostics(
    base_dir: str = "diagnostics",
    dataset_name: str | None = None,
    run_options: dict | None = None,
    iteration_data=None,
    transition_data=None,
    candidate_data=None,
    elapsed_time: float = 0.0,
) -> Path:
    resolved_dataset = dataset_name if dataset_name else "Custom"
    safe_dataset = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in resolved_dataset)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(base_dir) / f"{safe_dataset}_{timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    merged_options = dict(Scheduler.BASE_RUN_OPTIONS)
    if run_options:
        merged_options.update(run_options)

    soft_weight = float(merged_options["Soft/Custom Weight"])

    # 1. Save iteration_data.csv
    if isinstance(iteration_data, pd.DataFrame):
        iter_df = iteration_data.copy()
        iter_df.to_csv(run_dir / "iteration_data.csv", index=False)
    elif isinstance(iteration_data, list):
        iter_df = pd.DataFrame(iteration_data)
        iter_df.to_csv(run_dir / "iteration_data.csv", index=False)
    else:
        iter_df = pd.DataFrame()

    # 2. Save transition_data.csv
    if isinstance(transition_data, pd.DataFrame):
        trans_df = transition_data.copy()
        trans_df.to_csv(run_dir / "transition_data.csv", index=False)
    elif isinstance(transition_data, list):
        trans_df = pd.DataFrame(transition_data)
        trans_df.to_csv(run_dir / "transition_data.csv", index=False)
    else:
        trans_df = pd.DataFrame()

    # 3. Save candidate_data.json & candidate_reason_counter.json
    if isinstance(candidate_data, dict):
        reason_counter = dict(sorted(candidate_data.items(), key=lambda item: item[1], reverse=True))
        total_candidates = int(sum(v for v in reason_counter.values() if isinstance(v, (int, float))))
        with open(run_dir / "candidate_data.json", "w", encoding="utf-8") as f:
            json.dump(candidate_data, f, indent=4)
        with open(run_dir / "candidate_reason_counter.json", "w", encoding="utf-8") as f:
            json.dump(reason_counter, f, indent=4)
    elif isinstance(candidate_data, pd.DataFrame):
        candidate_data.to_json(run_dir / "candidate_data.json", orient="records", indent=4)
        reason_counter = {}
        total_candidates = int(len(trans_df))
        with open(run_dir / "candidate_reason_counter.json", "w", encoding="utf-8") as f:
            json.dump(reason_counter, f, indent=4)
    else:
        reason_counter = {}
        total_candidates = int(len(trans_df))
        with open(run_dir / "candidate_data.json", "w", encoding="utf-8") as f:
            json.dump(candidate_data if candidate_data is not None else {}, f, indent=4)
        with open(run_dir / "candidate_reason_counter.json", "w", encoding="utf-8") as f:
            json.dump(reason_counter, f, indent=4)

    # 4. Compute starting and ending custom & weighted objective penalties
    start_custom_penalty = None
    end_custom_penalty = None
    start_weighted_objective = None
    end_weighted_objective = None

    if not iter_df.empty:
        first_row = iter_df.iloc[0]
        last_row = iter_df.iloc[-1]

        if "Current_Total" in iter_df.columns:
            start_custom_penalty = float(first_row["Current_Total"])
            end_custom_penalty = float(last_row["Current_Total"])
        elif "Current_Timing" in iter_df.columns and "Current_Order" in iter_df.columns:
            start_custom_penalty = float(first_row["Current_Timing"] + first_row["Current_Order"])
            end_custom_penalty = float(last_row["Current_Timing"] + last_row["Current_Order"])

        if "Current_Soft" in iter_df.columns and start_custom_penalty is not None and end_custom_penalty is not None:
            start_weighted_objective = round(
                float(first_row["Current_Soft"]) * soft_weight + start_custom_penalty, 4
            )
            end_weighted_objective = round(
                float(last_row["Current_Soft"]) * soft_weight + end_custom_penalty, 4
            )

    diagnostic_payload = {
        "dataset_name": resolved_dataset,
        "timestamp": datetime.now().isoformat(),
        "run_options": merged_options,
        "total_candidates_generated": total_candidates,
        "starting_custom_penalty": start_custom_penalty,
        "ending_custom_penalty": end_custom_penalty,
        "starting_weighted_objective_penalty": start_weighted_objective,
        "ending_weighted_objective_penalty": end_weighted_objective,
        "time_elapsed_seconds": round(float(elapsed_time), 4),
    }

    with open(run_dir / "diagnostic_summary.json", "w", encoding="utf-8") as f:
        json.dump(diagnostic_payload, f, indent=4)

    return run_dir


# --- SIDEBAR CONTROL PANEL ---
with st.sidebar:
    st.header("Configure Session")

    if st.button("Reset / Clear All Data 🔄", type="primary", use_container_width=True):
        for key in list(ss.keys()):
            del ss[key]
        st.rerun()

    st.radio(
        "Load Sample Benchmark:",
        options=["Brazil", "Hong Kong", "Italy", "Kosovo"],
        index=None,
        key="sample_dataset"
    )

    st.checkbox("Auto-jump to next tab", value=False, key="auto_jump_tabs")

    with st.expander("Advanced Options", expanded=False):
        xhstt_file = st.file_uploader("Convert XHSTT (.xml, utf-8) to CSV/JSON", type=["xml"])
        if xhstt_file:
            ss['XHSTT_FILE'] = xhstt_file.getvalue().decode("utf-8")
            with st.spinner("Converting..."):
                converted_files = xhstt_to_files(
                    xml_source=ss['XHSTT_FILE'],
                    return_dict=True
                )
                prefix = xhstt_file.name[:3]
                zip_buffer = io.BytesIO()
                with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                    for suffix, content in converted_files.items():
                        arcname = f"{prefix}_{suffix}"
                        zip_file.writestr(arcname, content)
                zip_buffer.seek(0)

            st.success("Converted!")
            st.download_button(
                label="📦 Download (.zip)",
                data=zip_buffer,
                file_name=f"{prefix}_canonical_files.zip",
                mime="application/zip"
            )

# --- SAMPLE DATASET MANAGEMENT ---
if ss['sample_dataset']:
    if ss['current_sample_dataset'] != ss['sample_dataset']:
        ss['current_sample_dataset'] = ss['sample_dataset']
        ss['sc'] = None
        ss['time_data'] = ss['lesson_data'] = ss['student_data'] = None
        ss['teacher_data'] = ss['lesson_traits_data'] = None
        ss['constraint_data'] = {}
        ss['time_configured'] = ss['solution_parsed'] = ss['data_valid'] = ss['schedule_loaded'] = False

    local_data, solution_file = Scheduler.load_local_files(ss['sample_dataset'])
    ss['time_data'] = local_data["time_data"]
    ss['lesson_data'] = local_data["lesson_data"]
    ss['student_data'] = local_data["student_data"]
    ss['teacher_data'] = local_data["teacher_data"]
    ss['lesson_traits_data'] = local_data["lesson_traits_data"]
    ss['constraint_data'] = local_data["constraint_data"]

    ss['solution_file'] = None
    if os.path.exists(solution_file):
        with open(solution_file, 'r', encoding='utf-8') as file:
            ss['solution_file'] = file.read()
    else:
        st.warning("No solution file found.")
    st.sidebar.success(f"Loaded {ss['sample_dataset']} Benchmark.")

st.title("School Scheduler")

# --- MAIN WORKFLOW TABS ---
tab_input, tab_solver, tab_results = st.tabs(["1️⃣ Upload Data", "2️⃣ Run Solver", "3️⃣ View Schedule"])

# ==========================================
# TAB 1: Upload Data
# ==========================================
with tab_input:
    if ss['sample_dataset']:
        if ss['time_data']:
            process_time_data(ss)
    else:
        st.subheader("1. Configure Schedule Dimensions")
        time_tab1, time_tab2, time_tab3 = st.tabs(["🛠️ Visual Builder (Recommended)", "📁 Upload JSON (Adv.)", "✍️ Paste/Edit JSON (Adv.)"])

        with time_tab1:
            st.markdown("#### Time Slots")
            st.caption("Configure active days and set individual period counts per day.")

            selected_days = st.multiselect(
                "Select Applicable Days",
                options=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                default=["Mon", "Tue", "Wed", "Thu", "Fri"],
                key="form_days"
            )

            if not selected_days:
                st.warning("Please select at least one active day above.")
            else:
                st.markdown("##### 📅 Periods Per Day")

                if ss['saved_day_counts'] is None:
                    initial_day_counts = pd.DataFrame([
                        {"Day": day, "Periods": 10} for day in selected_days
                    ])
                else:
                    existing_df = ss["saved_day_counts"]
                    existing_days = set(existing_df["Day"]) if "Day" in existing_df.columns else set()

                    new_rows = []
                    for day in selected_days:
                        if day in existing_days:
                            p_val = existing_df.loc[existing_df["Day"] == day, "Periods"].values[0]
                            new_rows.append({"Day": day, "Periods": p_val})
                        else:
                            new_rows.append({"Day": day, "Periods": 10})
                    initial_day_counts = pd.DataFrame(new_rows)

                raw_edited_counts = st.data_editor(
                    initial_day_counts,
                    column_config={
                        "Day": st.column_config.TextColumn("Day", disabled=True, width="small"),
                        "Periods": st.column_config.NumberColumn("Period Count", min_value=1, max_value=20, step=1, required=True)
                    },
                    hide_index=True,
                    num_rows="fixed",
                    key="form_day_period_counts_editor"
                )

                edited_day_counts = pd.DataFrame(raw_edited_counts).set_index("Day").reindex(selected_days).reset_index()
                ss["saved_day_counts"] = edited_day_counts

                if all(edited_day_counts["Periods"]):
                    num_periods_by_day = dict(zip(edited_day_counts["Day"], edited_day_counts["Periods"]))
                    max_periods = max(num_periods_by_day.values()) if num_periods_by_day else 11

                    st.divider()
                    c_lunch, c_start, c_dur, c_break = st.columns(
                        4,
                        vertical_alignment="bottom"
                    )
                    lunch_period = None
                    with c_lunch:
                        lunch_options = ["N/A"] + list(range(int(max_periods)))
                        selected_lunch = st.selectbox(
                            "Lunch Period (Optional)",
                            options=lunch_options,
                            index=7 if max_periods > 6 else 0,
                            key="form_lunch_period_select"
                        )

                        enable_lunch = selected_lunch != "None" and selected_lunch != "N/A"
                        if enable_lunch:
                            lunch_period = int(selected_lunch)

                    with c_start:
                        start_time_val = st.time_input("School Start Time", value=time(8, 0), step=300, key="gen_start_time")
                    with c_dur:
                        default_period_dur = st.number_input("Default Period Duration (mins)", min_value=5, max_value=180, value=45, step=5, key="gen_period_dur")
                    with c_break:
                        break_duration = st.number_input("In-Between Break (mins)", min_value=0, max_value=60, value=5, step=1, key="gen_break_dur")

                    generated_rows = []
                    for i in range(1, int(max_periods) + 1):
                        p_dur = int(default_period_dur)
                        label = f"Period {i} (Lunch)" if (enable_lunch and i == lunch_period) else f"Period {i}"
                        generated_rows.append({
                            "Period Label": label,
                            "Duration (mins)": p_dur
                        })

                    base_df = pd.DataFrame(generated_rows)

                    if "form_period_editor" in st.session_state and "edited_rows" in st.session_state.form_period_editor:
                        for row_idx, changes in st.session_state.form_period_editor["edited_rows"].items():
                            if "Duration (mins)" in changes and changes["Duration (mins)"] is not None:
                                base_df.loc[row_idx, "Duration (mins)"] = changes["Duration (mins)"]

                    curr_dt = datetime.combine(datetime.today(), start_time_val)
                    time_ranges = []

                    for _, row in base_df.iterrows():
                        dur = int(row["Duration (mins)"])
                        end_dt = curr_dt + timedelta(minutes=dur)
                        time_ranges.append(f"{curr_dt.strftime('%H:%M')}-{end_dt.strftime('%H:%M')}")
                        curr_dt = end_dt + timedelta(minutes=int(break_duration))

                    base_df["Calculated Time Range"] = time_ranges

                    st.markdown("##### 📝 Preview & Fine-Tune Time Ranges")

                    edited_df = st.data_editor(
                        base_df,
                        column_config={
                            "Period Label": st.column_config.TextColumn("Period", disabled=True, width="medium"),
                            "Duration (mins)": st.column_config.NumberColumn("Duration (mins)", min_value=1, max_value=240, step=1, required=True, width="medium"),
                            "Calculated Time Range": st.column_config.TextColumn("Calculated Time Range", disabled=True, width="medium"),
                        },
                        hide_index=True,
                        num_rows="fixed",
                        key="form_period_editor"
                    )
                    ss["saved_period_df"] = edited_df

                    if st.button("Apply Form Configuration", type="primary", key="form_apply_btn", width='stretch'):
                        ss['time_configured'] = True
                        period_to_time = dict(zip([str(i) for i in range(int(max_periods))], edited_df["Calculated Time Range"]))

                        formatted_json = {
                            "days": selected_days,
                            "num_periods_by_day": num_periods_by_day,
                            "period_to_time": period_to_time,
                            "time_groups": {},
                        }

                        if enable_lunch and lunch_period is not None:
                            formatted_json["lunch_period"] = int(lunch_period)

                        ss['time_data'] = formatted_json
                        ss['sc'] = None
                        ss['time_configured'] = False

        with time_tab2:
            time_file = st.file_uploader("Upload Time Configuration (JSON)", type=["json"], key="time_json_uploader")
            if time_file:
                try:
                    parsed_time = Scheduler.parse_file_data(time_file, format_type="json")
                    ss['time_data'] = parsed_time
                except Exception as e:
                    st.error(f"Failed to parse uploaded JSON file: {e}")

        with time_tab3:
            st.markdown("Edit or paste your JSON configuration below:")
            initial_code = load_default_json_template("sample_data/template-time_info.json")

            custom_buttons = [{
                "name": "Apply JSON Config",
                "feather": "Check",
                "alwaysOn": True,
                "commands": ["submit"],
                "style": {"top": "0.5rem", "right": "0.5rem"}
            }]

            editor_response = code_editor(
                code=initial_code,
                lang="json",
                height=25,
                buttons=custom_buttons,
                key="time_json_code_editor"
            )

            if editor_response['type'] == "submit" and editor_response['text']:
                edited_text = editor_response['text']
                try:
                    parsed_json = json.loads(edited_text)
                    ss['time_data'] = parsed_json
                    ss['sc'] = None
                    ss['time_configured'] = False
                    st.success("Custom JSON times applied successfully!")
                except json.JSONDecodeError as e:
                    st.error(f"Syntax Error in JSON: {e}")

        if ss['time_data']:
            process_time_data(ss)

        if ss['time_configured']:
            st.divider()
            st.subheader("2. Configure Lessons")
            dataframes = get_dataframes()
            if len(dataframes) == 3:
                ss['lesson_data'], ss['student_data'], ss['teacher_data'] = tuple(dataframes)
                ss['lesson_people_configured'] = True

                if ss['custom_groups'] == {}:
                    ss['custom_groups'] = {
                        "ResourceGroup": [
                            ("all_people", list(ss['teacher_data']["Name"]) + list(ss['student_data']["Name"])),
                            ("all_students", list(ss['student_data']["Name"])),
                            ("all_teachers", list(ss['teacher_data']["Name"]))
                        ],
                        "EventGroup": [("all_lessons", list(ss['lesson_data']["Name"]))],
                        "TimeGroup": [("all_times", [t.id for t in ss['sc'].time_obj_list])]
                    }
                    ss['group_name_set'] = set(["all_people", "all_students", "all_teachers", "all_lessons", "all_times"])
                    for group_name, group_obj in ss['sc'].time_groups_map.items():
                        ids = [t.id for t in group_obj.times]
                        ss['custom_groups']["TimeGroup"].append((f"{group_name}", ids))
                        ss['group_name_set'].add(group_name)

                    add_groups_to_data(
                        ss["custom_groups"],
                        ss['time_data'],
                        ss['lesson_data'],
                        ss['student_data'],
                        ss['teacher_data']
                    )

        if ss['lesson_people_configured']:
            st.header("3. Schedule Rules")

            c_tab1, c_tab2, c_tab3 = st.tabs(["🛠️ Visual Builder (Recommended)", "📁 Upload JSON (Adv.)", "✍️ Paste/Edit JSON (Adv.)"])

            with c_tab1:
                constraint_data = render_constraint_builder(ss)
                if constraint_data:
                    ss['constraint_data'] = constraint_data
                    st.success("Constraints Applied!")
            with c_tab2:
                constraints_file = st.file_uploader("Upload constraints.json", type=["json"], key="constraints_uploader")
                if constraints_file:
                    try:
                        parsed_c = Scheduler.parse_file_data(constraints_file, "json")
                        if isinstance(parsed_c, dict):
                            ss['constraint_data'] = parsed_c
                            st.success("Constraints merged with current group definitions.")
                    except Exception as e:
                        st.error(f"Error parsing constraints: {e}")
            with c_tab3:
                constraints_file = None
                st.markdown("Edit or paste your JSON configuration below:")
                initial_code = load_default_json_template("sample_data/template-constraints.json")

                st.write(initial_code)
                custom_buttons = [{
                    "name": "Apply JSON Config",
                    "feather": "Check",
                    "alwaysOn": True,
                    "commands": ["submit"],
                    "style": {"top": "0.5rem", "right": "0.5rem"}
                }]

                editor_response = code_editor(
                    code=initial_code,
                    lang="json",
                    height=25,
                    buttons=custom_buttons,
                    key="constraint_json_code_editor"
                )

                if editor_response['type'] == "submit" and editor_response['text']:
                    edited_text = editor_response['text']
                    try:
                        parsed_json = json.loads(edited_text)
                        ss['constraint_data'] = parsed_json
                        st.success("Custom JSON constraints applied successfully!")
                    except json.JSONDecodeError as e:
                        st.error(f"Syntax Error in JSON: {e}")

            st.divider()

            with st.expander("Configure Custom Traits (Adv.)"):
                traits_file = st.file_uploader("Upload lesson_traits.csv", type=["csv"], key="traits_uploader")
                if traits_file:
                    ss['lesson_traits_data'] = traits_file

    if all([
        ss['time_configured'],
        ss['lesson_data'] is not None,
        ss['student_data'] is not None,
        ss['teacher_data'] is not None,
        ss['constraint_data'] is not None
    ]):
        if st.button("Validate & Process Input Data", type="primary", width='stretch'):
            ss['data_valid'], result = process_data(
                ss['sc'],
                ss['student_data'],
                ss['teacher_data'],
                ss['lesson_data'],
                ss['lesson_traits_data'],
                ss['constraint_data']
            )
            if ss['data_valid']:
                ss['lesson_list'], ss['student_list'], ss['teacher_list'], \
                ss['lesson_map'], ss['student_map'], ss['teacher_map'], \
                ss['constraint_list'] = result
                st.success("Validation successful! Proceeding to Solver tab...")
                time_lib.sleep(1.5)

                if ss['auto_jump_tabs']:
                    components.html(
                        """
                        <script>
                            setTimeout(function() {
                                var tabs = window.parent.document.querySelectorAll('button[data-baseweb="tab"], [data-testid="stTab"]');
                                if (tabs.length > 1) {
                                    tabs[1].click();
                                }
                            }, 100);
                        </script>
                        """,
                        height=0,
                    )
            else:
                st.error(f"Validation failed: {result}")

# ==========================================
# TAB 2: Run Solver
# ==========================================
with tab_solver:
    if not ss['data_valid']:
        st.info("Please validate your input data in Tab 1 before running the solver.")
    else:
        st.subheader("Initial Solution Generation")
        with st.expander("Override Solver Parameters (Adv.)", expanded=False):
            ss['khe_max_time'] = st.slider("Max KHE Run Time (seconds)", value=int(DEFAULT_CONFIG['ps_time_limit']), min_value=30, max_value=3600, step=10)
            ss['khe_threads'] = st.slider("Number of KHE Threads", value=int(DEFAULT_CONFIG['ps_threads']), min_value=1, max_value=20)
            ss['khe_solutions'] = st.slider("Number of Independent Solutions", value=int(DEFAULT_CONFIG['ps_make']), min_value=1, max_value=20)
            st.warning("Changing these settings may result in unexpected behavior. Please refer to the documentation.")
        
        with st.expander("📁 Upload Existing Solution (CSV)"):
            solution_upload_file = st.file_uploader("Upload CSV Solution (adv.)", type=["csv"], key="solution_uploader")
            if solution_upload_file is not None:
                ss['solution_file'] = pd.read_csv(solution_upload_file)
                
        if st.button("🚀 Load / Generate Schedule Solution", type="primary", width='stretch'):
            ss['sc'].class_reset()
            init_args = [ss['lesson_list'], ss['student_list'], ss['teacher_list'], ss['lesson_map']]
            if ss['constraint_list']:
                init_args.append(ss['constraint_list'])
            ss['sc'].initialize_scheduler(*init_args)
            
            with st.status("Running Schedule Optimization...", expanded=True) as status:
                if isinstance(ss['solution_file'], pd.DataFrame):
                    st.write("Existing csv schedule detected")
                elif isinstance(ss['solution_file'], str) and ss['solution_file']:
                    st.write("Generating from sample!")
                    st.write(ss['solution_file'][:100])
                else:
                    try:
                        ss['solution_parsed'] = ss['schedule_loaded'] = False
                        status.write("Generating XHSTT XML from CSV/JSON files...")
                        files = (ss['lesson_data'], ss['teacher_data'], ss['student_data'], ss['constraint_data'])
                        ss['XHSTT_FILE'] = files_to_xhstt(ss['sc'], status, files, delimiter="-")
                        status.write("Found / Created XHSTT File! Running Solver")
                        ss['solution_file'] = run_khe_solver(ss['XHSTT_FILE'])
                        status.write("Solution found! Parsing KHE Solver output...")
                    except Exception as e:
                        st.error(f"Solver Error: {e}")
                        if ss['XHSTT_FILE']:
                            st.info("Inspect or fix the generated XML schema locally:")
                            st.download_button(
                                label="⚠️ Download Invalid XHSTT XML",
                                data=ss['XHSTT_FILE'],
                                file_name="debug_invalid_schedule.xml",
                                mime="application/xml",
                                key="download_failed_xml_btn"
                            )
                            
            if isinstance(ss['solution_file'], pd.DataFrame) or isinstance(ss['solution_file'], str):
                try:
                    ss['clash_info'] = parse_solution(ss['sc'], ss['solution_file'])
                except Exception as e:
                    st.write(e)
                ss['solution_parsed'] = ss['schedule_loaded'] = True
                ss['postprocessing_done'] = False
                
        if ss['schedule_loaded']:
            st.divider()
            run_options = None
            soft_to_custom_ratio = st.number_input(
                "Importance of existing soft constraints relative to our custom constraints, capped at 1000x.",
                value=int(Scheduler.BASE_RUN_OPTIONS["Soft/Custom Weight"]),
                min_value=1,
                max_value=50,
                step=1,
                key="soft_to_custom_ratio"
            )
            max_iterations = st.number_input(
                "Total number of attempts/iterations. Used to limit time of task and determine extent of exploration",
                min_value=1,
                max_value=1000000,
                value=int(Scheduler.BASE_RUN_OPTIONS["Total Iterations"]),
                step=50,
                key="max_iterations_input"
            )
            
            with st.expander("Override Algorithm Parameters (Adv.)", expanded=False):
                move_acceptance_options_list = ["Simulated Annealing", "Fixed Temperature Metropolis", "First Improvement", "Best Improvement"]
                move_acceptance_rule = st.radio(
                    "Move Acceptance Method",
                    options=move_acceptance_options_list,
                    index=move_acceptance_options_list.index(Scheduler.BASE_RUN_OPTIONS["Acceptance Method"]),
                    horizontal=True,
                    key="move_acceptance_method"
                )
                
                if move_acceptance_rule == "Simulated Annealing":
                    max_candidates = 1
                    st.markdown("#### Simulated Annealing Parameters")
                    col1, col2 = st.columns(2)
                    with col1:
                        start_temp = st.number_input(
                            "Starting Temperature",
                            min_value=0.1,
                            max_value=500.0,
                            value=float(Scheduler.BASE_RUN_OPTIONS["Starting Temperature"]),
                            step=0.5,
                            format="%.3f",
                            key="start_temp_input",
                        )
                    with col2:
                        cooling_rate = st.slider(
                            "Cooling Rate",
                            min_value=0.8500,
                            max_value=0.9999,
                            value=float(Scheduler.BASE_RUN_OPTIONS["Cooling Rate"]),
                            step=0.0010,
                            format="%.4f",
                            key="cooling_rate_slider"
                        )
                elif move_acceptance_rule == "Fixed Temperature Metropolis":
                    st.markdown("#### Metropolis Parameters")
                    start_temp = st.number_input(
                        "Starting Temperature",
                        min_value=0.1,
                        max_value=500.0,
                        value=float(Scheduler.BASE_RUN_OPTIONS["Starting Temperature"]),
                        step=0.5,
                        format="%.3f",
                        key="start_temp_input",
                    )
                    cooling_rate = 0
                    max_candidates = 1
                else:
                    max_candidates = st.number_input(
                        "Maximum Candidates",
                        min_value=1,
                        max_value=1000,
                        value=Scheduler.BASE_RUN_OPTIONS["Maximum Candidates"],
                        step=1,
                        key="max_candidates_setting"
                    )
                    start_temp = 0
                    cooling_rate = 0
                    
                run_options = {
                    "Soft/Custom Weight": soft_to_custom_ratio,
                    "Total Iterations": max_iterations,
                    "Acceptance Method": move_acceptance_rule,
                    "Starting Temperature": start_temp,
                    "Cooling Rate": cooling_rate,
                    "Maximum Candidates": max_candidates
                }
                
            if st.button(f"⚡ Run Postprocessing w/ {move_acceptance_rule}", width='stretch'):
                with st.spinner("Optimizing schedule distribution..."):
                    if ss['sc'].start_snapshot and not any(cell.lessons for row in ss['sc'].ACTIVE_SCHEDULE for cell in row):
                        ss['sc'].apply_snapshot(apply_origin=True)
                    opt_result = run_schedule_optimization(ss['sc'], run_options=run_options)
                    ss['elapsed_time'], ss['clash_info'], ss['iteration_data'], ss['transition_data'], ss['candidate_data'] = opt_result
                    ss['last_run_options'] = run_options
                    saved_dir = save_optimization_diagnostics(
                        base_dir="diagnostics",
                        dataset_name=ss['sample_dataset'],
                        run_options=run_options,
                        iteration_data=ss['iteration_data'],
                        transition_data=ss['transition_data'],
                        candidate_data=ss['candidate_data'],
                        elapsed_time=ss['elapsed_time'],
                    )
                    ss['last_diagnostic_dir'] = str(saved_dir)
                    ss['postprocessing_done'] = True
                    ss['sc'].apply_snapshot(apply_origin=False)
                    
                    st.success(f"Postprocessing complete! Diagnostics saved to `{saved_dir}`.")
                    time_lib.sleep(1.5)
                    if ss['auto_jump_tabs']:
                        components.html(
                            """
                            <script>
                                setTimeout(function() {
                                    var tabs = window.parent.document.querySelectorAll('button[data-baseweb="tab"], [data-testid="stTab"]');
                                    if (tabs.length > 2) {
                                        tabs[2].click();
                                    }
                                }, 100);
                            </script>
                            """,
                            height=0,
                        )
                        
            # ==========================================
            # BATCH RUN CONFIGURATION (NEW FEATURE)
            # ==========================================
            st.divider()
            st.subheader("Batch Run Configuration")
            st.caption("Upload a CSV file where columns match the run options keys to execute multiple runs sequentially.")
            batch_csv = st.file_uploader("Upload Batch CSV", type=["csv"], key="batch_csv_uploader")

            if batch_csv is not None:
                try:
                    batch_df = pd.read_csv(batch_csv)
                    required_cols = [
                        "Soft/Custom Weight",
                        "Total Iterations",
                        "Acceptance Method",
                        "Starting Temperature",
                        "Cooling Rate",
                        "Maximum Candidates",
                    ]
                    missing_cols = [c for c in required_cols if c not in batch_df.columns]
                    if missing_cols:
                        st.error(f"Missing required columns in CSV: {missing_cols}")
                    else:
                        st.write("Edit Batch Configuration:")
                        edited_batch_df = st.data_editor(
                            batch_df,
                            num_rows="dynamic",
                            use_container_width=True,
                            column_config={
                                "Soft/Custom Weight": st.column_config.NumberColumn(
                                    min_value=1.0, max_value=50.0, step=1.0, required=True
                                ),
                                "Total Iterations": st.column_config.NumberColumn(
                                    min_value=1, max_value=1000000, step=50, required=True
                                ),
                                "Acceptance Method": st.column_config.SelectboxColumn(
                                    options=[
                                        "Simulated Annealing",
                                        "Fixed Temperature Metropolis",
                                        "First Improvement",
                                        "Best Improvement",
                                    ],
                                    required=True,
                                ),
                                "Starting Temperature": st.column_config.NumberColumn(
                                    min_value=0.0, max_value=500.0, step=0.5, format="%.3f", required=True
                                ),
                                "Cooling Rate": st.column_config.NumberColumn(
                                    min_value=0.0, max_value=0.9999, step=0.0010, format="%.4f", required=True
                                ),
                                "Maximum Candidates": st.column_config.NumberColumn(
                                    min_value=1, max_value=1000, step=1, required=True
                                ),
                            },
                            key="batch_config_editor",
                        )

                        # Drop any completely empty rows added via dynamic editing
                        edited_batch_df = edited_batch_df.dropna(how="all").reset_index(drop=True)

                        if edited_batch_df.empty:
                            st.warning("Batch configuration table is empty.")
                        elif edited_batch_df[required_cols].isna().any().any():
                            st.warning("Please fill in all required fields in the batch table before running.")
                        elif st.button(f"⚡ Run Batch Postprocessing ({len(edited_batch_df)} runs)", width='stretch'):
                            # Ensure we start from the initial unoptimized snapshot
                            if ss['sc'].start_snapshot and not any(cell.lessons for row in ss['sc'].ACTIVE_SCHEDULE for cell in row):
                                ss['sc'].apply_snapshot(apply_origin=True)

                            progress_bar = st.progress(0)
                            status_text = st.empty()

                            all_results = []

                            for i, (_, row) in enumerate(edited_batch_df.iterrows()):
                                run_options = row.to_dict()
                                run_options["Soft/Custom Weight"] = float(run_options["Soft/Custom Weight"])
                                run_options["Total Iterations"] = int(run_options["Total Iterations"])
                                run_options["Maximum Candidates"] = int(run_options["Maximum Candidates"])
                                run_options["Starting Temperature"] = float(run_options["Starting Temperature"])
                                run_options["Cooling Rate"] = float(run_options["Cooling Rate"])

                                status_text.text(f"Running iteration {i + 1}/{len(edited_batch_df)}: {run_options['Acceptance Method']}")

                                # Reset to initial snapshot for independent runs
                                if ss['sc'].start_snapshot:
                                    ss['sc'].apply_snapshot(apply_origin=True)

                                opt_result = run_schedule_optimization(ss['sc'], run_options=run_options)
                                elapsed_time, clash_info, iteration_data, transition_data, candidate_data = opt_result

                                saved_dir = save_optimization_diagnostics(
                                    base_dir="diagnostics",
                                    dataset_name=ss['sample_dataset'],
                                    run_options=run_options,
                                    iteration_data=iteration_data,
                                    transition_data=transition_data,
                                    candidate_data=candidate_data,
                                    elapsed_time=elapsed_time,
                                )

                                all_results.append({
                                    "run_index": i,
                                    "elapsed_time": elapsed_time,
                                    "diagnostic_dir": str(saved_dir),
                                    **run_options
                                })

                                progress_bar.progress((i + 1) / len(edited_batch_df))

                            status_text.text("Batch processing complete!")
                            st.success(f"Batch processing complete! {len(all_results)} runs executed.")

                            summary_df = pd.DataFrame(all_results)
                            st.dataframe(summary_df, use_container_width=True)

                            # Update session state with the last run's results for Tab 3 viewing
                            ss['elapsed_time'] = all_results[-1]['elapsed_time']
                            ss['last_run_options'] = run_options
                            ss['last_diagnostic_dir'] = all_results[-1]['diagnostic_dir']
                            ss['postprocessing_done'] = True

                            ss['sc'].apply_snapshot(apply_origin=True)

                            if ss['auto_jump_tabs']:
                                components.html(
                                    """
                                    <script>
                                        setTimeout(function() {
                                            var tabs = window.parent.document.querySelectorAll('button[data-baseweb="tab"], [data-testid="stTab"]');
                                            if (tabs.length > 2) {
                                                tabs[2].click();
                                            }
                                        }, 100);
                                    </script>
                                    """,
                                    height=0,
                                )
                except Exception as e:
                    st.error(f"Error reading or processing CSV: {e}")
                    st.code(traceback.format_exc(), language="python")
            if ss['postprocessing_done'] and ss['last_diagnostic_dir']:
                st.divider()
                st.caption(f"Latest local diagnostics directory: `{ss['last_diagnostic_dir']}`")

# ==========================================
# TAB 3: RESULTS & View Schedule
# ==========================================
with tab_results:
    if not ss['schedule_loaded']:
        st.info("Please run the solver in Tab 2 before accessing schedules.")
    else:
        st.caption("Active Status: " + ("Postprocessed Schedule" if ss['postprocessing_done'] else "Initial Unoptimized Schedule"))

        if ss['clash_info'] is not None:
            clash_df_student = pd.DataFrame(ss['clash_info']["student"] if "student" in ss['clash_info'] else [])
            clash_df_teacher = pd.DataFrame(ss['clash_info']["teacher"] if "teacher" in ss['clash_info'] else [])

            st.subheader("📊 Conflict Analysis")

            total_student_clashes = len(clash_df_student)
            total_teacher_clashes = len(clash_df_teacher)

            if total_student_clashes == 0 and total_teacher_clashes == 0:
                st.success("Zero conflicts detected! All student and teacher assignments satisfied. ✅")
            else:
                tab_student, tab_teacher = st.tabs(["👨‍🎓 Student Clashes", "👩‍🏫 Teacher Clashes"])

                # --- 1. STUDENT CLASHES TAB ---
                with tab_student:
                    if clash_df_student.empty:
                        st.info("No student clashes detected!")
                    else:
                        with st.expander("View Clashes by Lessons", expanded=False):
                            pairing_summary_student = (
                                clash_df_student.groupby("Conflicting Classes")
                                .size()
                                .reset_index(name="Affected Students")
                                .sort_values("Affected Students", ascending=False)
                            )
                            st.dataframe(pairing_summary_student, width='stretch', hide_index=True)

                            chart_df_student = (
                                clash_df_student.groupby("Conflicting Classes")
                                .size()
                                .reset_index(name="Count")
                                .sort_values(by="Count", ascending=False)
                            )
                            chart_df_student["Conflicting Classes"] = pd.Categorical(
                                chart_df_student["Conflicting Classes"],
                                categories=chart_df_student["Conflicting Classes"],
                                ordered=True
                            )

                            chart_student = (
                                alt.Chart(chart_df_student)
                                .mark_bar()
                                .encode(
                                    x=alt.X("Count:Q"),
                                    y=alt.Y("Conflicting Classes:N", sort=None),
                                )
                            )
                            st.altair_chart(chart_student, use_container_width=True)

                        with st.expander("View Clashes by Students", expanded=False):
                            st.dataframe(
                                clash_df_student[["Name", "Slot", "Conflicting Classes"]],
                                use_container_width=True,
                                hide_index=True
                            )

                # --- 2. TEACHER CLASHES TAB ---
                with tab_teacher:
                    if clash_df_teacher.empty:
                        st.info("No teacher clashes detected!")
                    else:
                        with st.expander("View Clashes by Lessons", expanded=False):
                            pairing_summary_teacher = (
                                clash_df_teacher.groupby("Conflicting Classes")
                                .size()
                                .reset_index(name="Affected Teachers")
                                .sort_values("Affected Teachers", ascending=False)
                            )
                            st.dataframe(pairing_summary_teacher, width='stretch', hide_index=True)

                            chart_df_teacher = (
                                clash_df_teacher.groupby("Conflicting Classes")
                                .size()
                                .reset_index(name="Count")
                                .sort_values(by="Count", ascending=False)
                            )
                            chart_df_teacher["Conflicting Classes"] = pd.Categorical(
                                chart_df_teacher["Conflicting Classes"],
                                categories=chart_df_teacher["Conflicting Classes"],
                                ordered=True
                            )

                            chart_teacher = (
                                alt.Chart(chart_df_teacher)
                                .mark_bar()
                                .encode(
                                    x=alt.X("Count:Q"),
                                    y=alt.Y("Conflicting Classes:N", sort=None),
                                )
                            )
                            st.altair_chart(chart_teacher, use_container_width=True)

                        with st.expander("View Clashes by Teachers", expanded=False):
                            st.dataframe(
                                clash_df_teacher[["Name", "Slot", "Conflicting Classes"]],
                                use_container_width=True,
                                hide_index=True
                            )
        st.divider()
        st.subheader("🔍 Individual Schedule Inspector")

        view_type = st.radio("Entity Type:", options=["Student", "Teacher"], horizontal=True, key="schedule_type")
        person_map = ss['student_map'] if view_type == "Student" else ss['teacher_map']

        selected_name = st.selectbox("Select Person", options=list(person_map.keys()), index=None, key="person_select_dropdown")

        if selected_name:
            person = person_map[selected_name]
            st.markdown(f"### Schedule: **{person.name}**")

            if view_type == "Student" and person.get_credits() > 0:
                st.caption(f"Total Assigned Credits: {person.get_credits()}")

            grid_data = []
            for p_idx in range(len(person.schedule)):
                row_data = []
                for d_idx in range(len(person.schedule[p_idx])):
                    cell = person.schedule[p_idx][d_idx]
                    row_data.append("" if not cell.lessons else "\n".join([l.name for l in cell.lessons]))
                grid_data.append(row_data)

            schedule_df = pd.DataFrame(
                grid_data,
                columns=list(ss['sc'].idx_to_day.values()),
                index=list(ss['time_data']['period_to_time'].values())
            )

            st.dataframe(
                schedule_df.style.set_properties(**{'white-space': 'pre-wrap', 'text-align': 'center'}),
                width='stretch',
                height=450
            )

        st.divider()
        with st.expander("🔒 Master Schedule Administration"):
            if ss['sc'].ACTIVE_SCHEDULE is not None:
                try:
                    master_result = Scheduler.display_master_schedule(ss['sc'].ACTIVE_SCHEDULE)
                    master_df = pd.DataFrame(
                        master_result,
                        columns=list(ss['sc'].idx_to_day.values()),
                        index=pd.Index(list(ss['time_data']['period_to_time'].values()))
                    )
                    st.dataframe(
                        master_df.style.set_properties(**{'white-space': 'pre-wrap', 'font-size': '11px'}),
                        width='stretch',
                        height=500
                    )
                except Exception as e:
                    st.error(f"Formatting error: {e}")
            else:
                st.warning("No active schedule available to display.")