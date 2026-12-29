import os
import pandas as pd
import time
import signal
import subprocess
import shlex
import tempfile
import xml.etree.ElementTree as ET
import streamlit as st
from app_scheduler import Scheduler

DEFAULT_CONFIG = {
    "ps_threads": 4,                # Reduced from 4 to halve RAM overhead per process
    "ps_make": 6,                   # Match thread count for 1 solve attempt per thread
    "ps_keep": 3,                   
    "gs_time_limit": "1200",         # Cap individual solver attempts at 10 minutes
    "ps_time_limit": "2400",        # Cap overall batch execution at 20 minutes
    "ps_recombine": "true",        # Disabled: prevents high-memory solution pool merging
    "ps_use_cache": "false",        
}
def run_khe_solver(xhstt_str: str, config: dict | None = None, is_retry: bool = False) -> str | None:
    temp_input_path = None
    temp_output_path = None

    if not config:
        config = DEFAULT_CONFIG.copy()

    status_prefix = "🔄 [Retry Fallback]" if is_retry else "🔄"
    st.toast(f"{status_prefix} KHE Solver is running...", icon="⏳")
    status_placeholder = st.empty()
    status_placeholder.info(f"{status_prefix} KHE Solver is running...")

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".xml", mode="w", encoding="utf-8") as temp_in:
            temp_in.write(xhstt_str)
            temp_input_path = temp_in.name

        with tempfile.NamedTemporaryFile(delete=False, suffix=".xml", mode="w", encoding="utf-8") as temp_out:
            temp_output_path = temp_out.name

        # Correct KHE syntax: khe -S <archive> <key=value options>
        cmd = [
            "/usr/bin/time", "-v", "-o", "debug.log", "-a",
            "./src_khe/khe",
            "-S", temp_input_path,
            "ps_soln_group=best_quality_schedule",
            "ps_threads=4",         # Single thread enables verbose progress logging
            "ps_make=4",
            "ps_keep=2",                   
            "gs_time_limit=1200",         # Cap individual solver attempts at 10 minutes
            "ps_time_limit=2400",        # Cap overall batch execution at 20 minutes
            "ps_recombine=true",        # high-memory solution pool merging
            "ps_use_cache=false", 
        ]

        formatted_cmd = f"{shlex.join(cmd)} > {temp_output_path}"
        with open("debug.log", "a", encoding="utf-8") as log_file:
            log_file.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] EXECUTING COMMAND:\n{formatted_cmd}\n\n")

        start_time = time.time()

        env = os.environ.copy()
        env["MALLOC_CHECK_"] = "2"

        ps_limit = int(config.get("ps_time_limit", 2400))
        python_timeout = ps_limit + 60

        # Redirect stdout to XML file, capture stderr for defect logs
        with open(temp_output_path, "w", encoding="utf-8") as out_file:
            result = subprocess.run(
                cmd,
                stdout=out_file,
                stderr=subprocess.PIPE,
                text=True,
                timeout=python_timeout,
                env=env
            )

        elapsed = time.time() - start_time

        with open(temp_output_path, "r", encoding="utf-8") as out_file:
            full_xml_output = out_file.read()

        # Log KHE's diagnostic stderr directly into debug.log
        with open("debug.log", "a", encoding="utf-8") as log_file:
            log_file.write(f"=== [KHE RUN LOGS - Elapsed: {elapsed:.2f}s] ===\n")
            if result.stderr:
                log_file.write(f"[STDERR / DEFECTS LOG]\n{result.stderr}\n")
            log_file.write("==========================================\n\n")

        if result.returncode == 0 and full_xml_output.strip():
            status_placeholder.success(f"✅ Solver completed in {elapsed:.1f}s!")
            with st.expander("📄 View & Download Raw XML Output"):
                st.download_button(
                    label="📥 Download Solution XML",
                    data=full_xml_output,
                    file_name="khe_solution.xml",
                    mime="application/xml",
                    key=f"download_khe_solution_btn_{int(is_retry)}"
                )
                st.code(full_xml_output[:1500] + ("..." if len(full_xml_output) > 1500 else ""), language="xml")

            return full_xml_output

        if result.returncode == -signal.SIGSEGV and not is_retry and config.get("ps_threads", 1) > 1:
            st.warning("⚠️ Multithreaded execution suffered a SIGSEGV. Retrying in single-threaded mode...")
            fallback_config = config.copy()
            fallback_config["ps_threads"] = 1
            fallback_config["ps_recombine"] = False
            return run_khe_solver(xhstt_str, config=fallback_config, is_retry=True)

        error_details = f"Process exited with error code {result.returncode}"
        error_log = f"{error_details}\n\n[STDERR Output]:\n{result.stderr or 'No stderr captured.'}"
        status_placeholder.error(f"❌ KHE Solver failed: {error_details}")

        with st.expander("⚠️ View Error Log & Download Faulty Input XML", expanded=True):
            st.download_button(
                label="⚠️ Download Input XHSTT XML (Debug)",
                data=xhstt_str,
                file_name="failed_khe_input.xml",
                mime="application/xml",
                key=f"download_failed_input_xml_btn_{int(is_retry)}"
            )
            st.divider()
            st.code(error_log, language="text")

        return None

    except subprocess.TimeoutExpired:
        error_msg = f"⏰ Solver execution timed out (> {python_timeout}s)."
        status_placeholder.error(error_msg)
        with open("debug.log", "a", encoding="utf-8") as log_file:
            log_file.write(f"[ERROR] {error_msg}\n\n")
        return None

    except Exception as e:
        error_msg = f"💥 Unexpected Python Runtime Error: {str(e)}"
        status_placeholder.error(error_msg)
        with open("debug.log", "a", encoding="utf-8") as log_file:
            log_file.write(f"[ERROR] {error_msg}\n\n")
        return None

    finally:
        if temp_input_path and os.path.exists(temp_input_path):
            os.remove(temp_input_path)
        if temp_output_path and os.path.exists(temp_output_path):
            os.remove(temp_output_path)
            
            
def read_solution_df(df: pd.DataFrame, sc: Scheduler):
    snapshot = {}
    swap_slots_set = set()
    for _, row in df.iterrows():
        lesson = row["Name"]
        time_slots = [sc.time_id_map[ts_id] for ts_id in row["TimeSlots"].split("^")]
        
        sorted(time_slots, key=lambda x: (x.day, x.period))
        
        ptr1 = 0
        while ptr1 < len(time_slots):
            ptr2 = ptr1 + 1
            curr_dur = 1
            
            while ptr2 < len(time_slots) and time_slots[ptr2].day == time_slots[ptr1].day:
                if time_slots[ptr2].period - time_slots[ptr2 - 1].period == 1:
                    curr_dur += 1
                    ptr2 += 1
                else:
                    break
                
            lesson_obj = sc.lesson_name_map[lesson]
            if lesson_obj not in snapshot:
                snapshot[lesson_obj] = []
            
            start_p = time_slots[ptr1].period
            start_d = time_slots[ptr1].day
            snapshot[lesson_obj].append(((start_p, start_d), curr_dur, 0))
            if lesson_obj.movable:
                swap_slots_set.add((lesson_obj, (start_p, start_d), curr_dur))
            
            ptr1 = ptr2
    sc.swap_slots_set = {s for s in swap_slots_set if s[0].students}
    sc.start_snapshot = snapshot
    return snapshot

def read_solution_custom(xml_source, sc: Scheduler):
    """
    Parses an XHSTT XML file directly from a raw file buffer or file path.
    Handles default durations, preassignments, and XHSTT duration expansion.
    """
    snapshot = {}
    swap_slots_set = set()
    try:
        if isinstance(xml_source, str):
            stripped = xml_source.lstrip()
            
            # If it starts with '<', it's raw XML content, NOT a file path
            if stripped.startswith('<'):
                root = ET.fromstring(xml_source)
            else:
                # It's a file path
                tree = ET.parse(xml_source)
                root = tree.getroot()

        elif hasattr(xml_source, 'read'):
            # It's a file-like buffer (e.g. Streamlit UploadedFile or BytesIO)
            xml_source.seek(0)
            # ET.parse handles file-like objects directly in Python!
            tree = ET.parse(xml_source)
            root = tree.getroot()
    except Exception as e:
        st.error(f"Failed to parse XML file: {e}")
        return snapshot

    # --- Step 1: Pre-index Instance Event Durations & Preassignments ---
    instance_events = {}
    for inst_event in root.findall("./Instances/Instance/Events/Event"):
        e_id = inst_event.get("Id")
        dur_node = inst_event.find("Duration")
        duration = int(dur_node.text) if dur_node is not None and dur_node.text else 1
        
        time_node = inst_event.find("Time")
        preassigned_time = time_node.get("Reference") if time_node is not None else None
        
        instance_events[e_id] = {
            "Duration": duration,
            "preassigned_time": preassigned_time
        }

    # --- Step 2: Isolate the Optimal Solution ---
    solution_nodes = root.findall("./SolutionGroups/SolutionGroup/Solution")
    if not solution_nodes:
        st.error("No Solution tags found under the SolutionGroup container.")
        return snapshot
    

    best_solution_node = solution_nodes[0]
    lowest_cost = float('inf')
    
    for soln in solution_nodes:
        eval_node = soln.find("Evaluation")
        if eval_node is not None:
            cost_attr = eval_node.get("Cost")
            if cost_attr is not None:
                try:
                    cost = int(cost_attr)
                    if cost < lowest_cost:
                        lowest_cost = cost
                        best_solution_node = soln
                except ValueError:
                    pass

    # --- Step 3: Process Explicit Solution Events ---
    solution_event_nodes = best_solution_node.findall("./Events/Event")
    for event_node in solution_event_nodes:
        event_ref = event_node.get("Reference")
        if not event_ref:
            continue
            
        inst_info = instance_events.get(event_ref, {"Duration": 1, "preassigned_time": None})

        # 1. Resolve Duration (Default to Instance Duration if omitted)
        dur_node = event_node.find("Duration")
        if dur_node is not None and dur_node.text:
            duration = int(dur_node.text)
        else:
            duration = inst_info["Duration"]

        # 2. Resolve Starting Time (Fallback to Instance Preassignment)
        time_node = event_node.find("Time")
        time_ref = None
        if time_node is not None:
            time_ref = time_node.get("Reference")
        else:
            time_ref = inst_info.get("preassigned_time")
        # 3. Build time tuples for multi-period events
        if time_ref and sc:
            lesson = sc.lesson_name_map.get(event_ref)
            time_slot = sc.time_id_map.get(time_ref)  
            if lesson and time_slot and duration:
                if lesson not in snapshot:
                    snapshot[lesson] = []
                snapshot[lesson].append(((time_slot.period, time_slot.day), duration, 0))
                if lesson.movable:
                    swap_slots_set.add((lesson, (time_slot.period, time_slot.day), duration))
                            
    # --- Step 4: Validate Total Period Counts ---
    if sc:
        for lesson, info in snapshot.items():
            assigned_count = 0
            for _, duration, _ in info:
                assigned_count += duration
            
            if assigned_count != lesson.duration:
                st.write(
                    f"Warning: Lesson '{lesson.name}' expected {lesson.duration} total periods, "
                    f"but assigned {assigned_count} slots in the solution."
                )

    sc.swap_slots_set = {s for s in swap_slots_set if s[0].students}                

    sc.start_snapshot = snapshot
    return snapshot