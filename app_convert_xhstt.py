import os
import json
import csv
import re
import io
import json
import requests
import random
import streamlit as st
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from app_scheduler import Scheduler
import pandas as pd

def clean_solution_groups(file_path):
    """
    Parses an XHSTT XML file, preserves only the last <SolutionGroup> 
    inside <SolutionGroups>, and overwrites the file.
    """
    try:
        tree = ET.parse(file_path)
        root = tree.getroot()
        
        solution_groups_parent = root.find(".//SolutionGroups")
        if solution_groups_parent is None:
            print(f"[-] Skip: No <SolutionGroups> container found in {os.path.basename(file_path)}.")
            return False
            
        groups = solution_groups_parent.findall("SolutionGroup")
        if not groups:
            print(f"[-] Skip: <SolutionGroups> is empty in {os.path.basename(file_path)}.")
            return False
            
        total_groups = len(groups)
        if total_groups == 1:
            print(f"[•] Neutral: {os.path.basename(file_path)} already has only 1 SolutionGroup.")
            return False
            
        last_group = groups[-1]
        for group in groups[:-1]:
            solution_groups_parent.remove(group)
            
        tree.write(file_path, encoding="utf-8", xml_declaration=True)
        print(f"[+] Success: Cleaned {os.path.basename(file_path)}. Removed {total_groups - 1} old groups; kept the last one.")
        return True

    except Exception as e:
        print(f"[!] Error processing {os.path.basename(file_path)}: {e}")
        return False

def get_xhstt_files_by_url(files_to_url):
    target_dir = "datasets"
    if not os.path.exists(target_dir):
        try:
            os.makedirs(target_dir)
            print(f"Created directory: {target_dir}")
        except Exception as e:
            print(f"Could not create directory: {e}")
            exit()
    try:
        for output_filename, url in files_to_url.items():
            response = requests.get(url, timeout=30)
            response.raise_for_status()
        
            full_path = os.path.join(target_dir, output_filename)
            with open(full_path, "wb") as f:
                f.write(response.content)
            print(f"Success! Saved as '{full_path}' without crashing.")
            clean_solution_groups(full_path)
    except Exception as e:
        print(f"Download failed: {e}")

# get_xhstt_files_by_url(
#     files_to_url = {
#         "Kosovo.xml": "https://www.utwente.nl/en/eemcs/dmmp/hstt/datasets/Kosovo/Instance1/KosovaInstance1.xml",
#         "BrazilOriginal.xml": "https://www.utwente.nl/en/eemcs/dmmp/hstt/datasets/Brazil/Instance4/BrazilInstance4.xml",  
#         "Italy.xml": "https://www.utwente.nl/en/eemcs/dmmp/hstt/datasets/Italy/Instance4/ItalyInstance4.xml",           
#     }
# )
def map_traits_to_target_in_memory(target_lessons_df, seed=42):
    random.seed(seed)
    """
    In-memory variant of map_traits_to_target. 
    Samples trait vectors from source_traits_path and assigns them to the DataFrame.
    """
    trait_cols = ['CogEffort', 'VS', 'VV', 'AS', 'AV', 'CS', 'CV', 'RS', 'RV']
    
    sampled_rows = random.choices(Scheduler.MRT_TUPLES, weights=Scheduler.MRT_WEIGHTS, k=len(target_lessons_df))
    data = [[weight] + res_vec for weight, res_vec in sampled_rows]
    
    sampled_traits = pd.DataFrame(data, columns=trait_cols)
            
    result_df = target_lessons_df[["Name"]].copy()
    for col in trait_cols:
        result_df[col] = sampled_traits[col]
        
    return result_df


def xhstt_to_files(
    xml_source, 
    output_dir="sample_data", 
    return_dict=False,
    delimiter="^",
):
    """
    Parses an XHSTT XML file (path or Streamlit UploadedFile) and converts all entities 
    and constraints into canonical JSON and CSV representations.

    If return_dict=True, skips all disk I/O and returns a dict mapping file suffixes
    to string contents.
    """
    is_file_path = isinstance(xml_source, str) and os.path.exists(xml_source)

    if is_file_path:
        tree = ET.parse(xml_source)
        root = tree.getroot()
        default_prefix = os.path.basename(xml_source)[:3]
    else:
        # Raw XML string in memory
        root = ET.fromstring(xml_source)
        default_prefix = "XHS"

    # 1. Look for <Instance Id="..."> inside <Instances>
    instance_elem = root.find(".//Instance")
    
    if instance_elem is not None and "Id" in instance_elem.attrib:
        instance_id = instance_elem.attrib["Id"]
        file_prefix = instance_id[:2] + "-"
    elif "Id" in root.attrib:
        # Fall back to root archive ID if no <Instance> tag is found
        file_prefix = root.attrib["Id"][:2] + "-"
    else:
        file_prefix = default_prefix
    file_prefix = file_prefix.upper()
    
    time_name_set = set()
    time_group_name_set = set()

    # ---------------------------------------------------------
    # 1. PARSE TIMES -> time_info.json
    # ---------------------------------------------------------
    days = []
    day_to_idx = {}
    
    day_id_to_name = {}
    # 1a. Parse days
    day_nodes = root.findall(".//Times/TimeGroups/Day")        
    for i, day_node in enumerate(day_nodes):
        day_id = day_node.get("Id")
        day_name = day_node.find("Name").text
        if day_name:
            days.append(day_name)
            day_to_idx[day_name] = i + 1
            day_id_to_name[day_id] = day_name
            
    num_periods_by_day = {day: 0 for day in days}
    time_groups = {}

    # 1b. Parse individual time slots and map to time groups
    time_nodes = root.findall(".//Times/Time")
    for time_node in time_nodes:
        time_id = time_node.get("Id")
        day_ref_node = time_node.find("Day")            
        if day_ref_node is not None:
            day_id = day_ref_node.get("Reference")
            day_name = day_id_to_name[day_id]
            if day_name in day_to_idx:
                day_idx = day_to_idx[day_name]
                # Increment period count and get 1-based period number
                num_periods_by_day[day_name] += 1
                period_num = num_periods_by_day[day_name]
                if day_id not in time_groups:
                    time_groups[day_id] = set()
                time_groups[day_id].add(time_id)
                
                tg_nodes = time_node.findall("TimeGroups/TimeGroup")
                for tg_node in tg_nodes:
                    tg_ref = tg_node.get("Reference")
                    # Exclude Day IDs so time_groups only contains custom groups
                    if tg_ref and tg_ref not in day_id_to_name:
                        if tg_ref not in time_groups:
                            time_groups[tg_ref] = set()
                        time_groups[tg_ref].add(time_id)
                        
                        # Auto-detect lunch period if group name contains 'lunch'
                        if "lunch" in tg_ref.lower():
                            detected_lunch_period = period_num

    # 1c. Generate synthetic time-slot labels ("0": "08:00-08:45", etc.)
    period_to_time = {}
    assumed_start = datetime.strptime(Scheduler.START_TIME_STR, "%H:%M")
    max_periods = max(num_periods_by_day.values())
    
    for i in range(1, max_periods + 1):
        end_time = assumed_start + timedelta(minutes=Scheduler.MINUTES_PER_PERIOD)
        start_str = assumed_start.strftime("%H:%M")
        end_str = end_time.strftime("%H:%M")
        period_to_time[str(i)] = f"{start_str}-{end_str}"
        assumed_start = end_time

    for k, v in time_groups.items():
        time_groups[k] = list(time_groups[k])

    # 1d. Assemble export payload
    time_info_data = {
        "days": days,
        "num_periods_by_day": num_periods_by_day,
        "period_to_time": period_to_time,
        "time_groups": time_groups
    }
    
    # Optional regex clean-up to keep [period, day] arrays compact on single lines in output JSON
    raw_json = json.dumps(time_info_data, indent=2)
    time_info_json = re.sub(
        r'\[\s*(\d+),\s*"([^"]+)"\s*\]', 
        r'[\1, "\2"]', 
        raw_json
    )
    
    # ---------------------------------------------------------
    # 2. PARSE RESOURCES -> teacher.csv & student.csv
    # ---------------------------------------------------------
    teacher_id_to_info = {}
    student_id_to_info = {}
    resource_name_set = set()
    resource_group_name_set = set()
    res_group_to_teachers = {}
    res_group_to_students = {}    
    
    resource_container = root.find("./Instances/Instance/Resources")
    for rg in resource_container.findall("ResourceGroups/ResourceGroup"):
        rg_id = rg.get("Id")
        r_type_node = rg.find("ResourceType")
        r_type = r_type_node.get("Reference")
        if rg_id:
            if r_type == "Teacher":
                res_group_to_teachers[rg_id] = []
            elif r_type == "Class":
                res_group_to_students[rg_id] = []
            resource_group_name_set.add(rg_id)
            
    resource_nodes = resource_container.findall("Resource")
    for r_node in resource_nodes:
        r_id = r_node.get("Id")
        r_name = r_node.find("Name").text
        
        resource_name_set.add(r_id)
        
        r_type_node = r_node.find("ResourceType")
        r_type = r_type_node.get("Reference") if r_type_node is not None else ""
        
        groups = []
        rg_container = r_node.find("ResourceGroups")
        if rg_container is not None:
            for rg in rg_container.findall("ResourceGroup"):
                rg_id = rg.get("Reference")
                groups.append(rg_id)
                
                if r_type == "Teacher":
                    res_group_to_teachers[rg_id].append(r_id)
                elif r_type == "Class":
                    res_group_to_students[rg_id].append(r_id)
        
        groups_str = delimiter.join(groups)
                
        if "Teacher" in r_type:
            if r_id not in teacher_id_to_info:
                teacher_id_to_info[r_id] = {}
            teacher_id_to_info[r_id]["Groups"] = groups_str
            teacher_id_to_info[r_id]["Class"] = []
            
        elif "Class" in r_type:
            if r_id not in student_id_to_info:
                student_id_to_info[r_id] = {}
            student_id_to_info[r_id]["Groups"] = groups_str
            student_id_to_info[r_id]["Class"] = []
            
        else:
            print(f"[-] Skip: Unknown resource type: {r_type}")
            continue
    
    print("Finish resources")
    
    
    lesson_id_to_info = {}
    event_nodes = root.findall("./Instances/Instance/Events/Event")
    event_name_set = set()
    event_group_name_set = set()
    
    for eg in root.findall(".//EventGroups/EventGroup"):
        eg_id = eg.get("Id") or eg.get("Reference")
        if eg_id:
            event_group_name_set.add(eg_id)
    
    for eg in root.findall(".//EventGroups/Course"):
            eg_id = eg.get("Id") or eg.get("Reference")
            if eg_id:
                event_group_name_set.add(eg_id)

    for e_node in event_nodes:
        e_name = e_node.get("Id")
        if e_name:
            event_name_set.add(e_name)
        duration_node = e_node.find("Duration")
        duration = int(duration_node.text) if (duration_node is not None and duration_node.text) else 1
        
        groups = []
        course_node = e_node.find("Course")
        if course_node is not None:    
            groups.append(course_node.get("Reference"))
            
        res_container = e_node.find("Resources")
        if res_container is not None:
            for res_ref in res_container.findall("Resource"):
                ref_id = res_ref.get("Reference")
                if not ref_id:
                    continue
                    
                # 1. Is this ID in our Teacher master list?
                if ref_id in teacher_id_to_info:
                    teacher_id_to_info[ref_id]["Class"].append(e_name)
                    
                # 2. Is this ID in our Student/Class master list?
                elif ref_id in student_id_to_info:
                    student_id_to_info[ref_id]["Class"].append(e_name)
                    
                else:
                    print(f"[-] Unrecognized resource reference: {ref_id}")
        
        res_group_container = e_node.find("ResourceGroups")
        if res_group_container is not None:
            for ref_group in res_group_container.findall("ResourceGroup"):
                ref = ref_group.get("Reference")
                if ref in res_group_to_teachers:
                    for teacher in res_group_to_teachers[ref]:
                        if "Class" not in teacher_id_to_info[teacher].keys():
                            teacher_id_to_info[teacher]["Class"] = []
                        teacher_id_to_info[teacher]["Class"].append(e_name)
                elif ref in res_group_to_students:
                    for student in res_group_to_students[ref]:
                        if "Class" not in student_id_to_info[student].keys():
                            student_id_to_info[student]["Class"] = []
                        student_id_to_info[student]["Class"].append(e_name)
        
        event_group_container = e_node.find("EventGroups")    
        if event_group_container is not None:
            event_groups = event_group_container.findall("EventGroup")
            for event_group in event_groups:
                ref = event_group.get("Reference")
                if ref:
                    groups.append(ref)        
        group_str = delimiter.join(groups)
        lesson_id_to_info[e_name] = {
            "Name": e_name,
            "Duration": duration,
            "Credits": 0,
            "Groups": group_str
        }
    
    for name, info in teacher_id_to_info.items():
        info["Class"] = delimiter.join(info["Class"])
        
    for name, info in student_id_to_info.items():
        info["Class"] = delimiter.join(info["Class"])
    
    teacher_rows = [{"Name": name, "Class": info["Class"], "Groups": info["Groups"]} 
                    for name, info in teacher_id_to_info.items()] if teacher_id_to_info else []
    student_rows = [{"Name": name, "Class": info["Class"], "Groups": info["Groups"]} 
                    for name, info in student_id_to_info.items()] if student_id_to_info else []

    lesson_rows = [{"Name": name, "Duration": info["Duration"], "Credits": info["Credits"], "Groups": info["Groups"]} 
                   for name, info in lesson_id_to_info.items()] if lesson_id_to_info else []

    # Helper function to serialize dict rows to CSV string
    def build_csv(fieldnames, rows):
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue()

    teacher_csv = build_csv(["Name", "Class", "Groups"], teacher_rows)
    student_csv = build_csv(["Name", "Class", "Groups"], student_rows)
    lesson_info_csv = build_csv(["Name", "Duration", "Credits", "Groups"], lesson_rows)

    # ---------------------------------------------------------
    # 3. PARSE CONSTRAINTS -> constraints.json
    # ---------------------------------------------------------
    # 1. Map XML paths to your validation sets and type labels
    validation_sets = {
        "Resources/Resource": ("Resources", resource_name_set), # Fixed
        "ResourceGroups/ResourceGroup": ("ResourceGroups", resource_group_name_set), # Fixed
        "Events/Event": ("Events", event_name_set),
        "EventGroups/EventGroup": ("EventGroups", event_group_name_set),
    }

    # 2. Helper to grab and validate references in one line
    def get_refs(node, xpath, valid_set=None):
        refs = {el.get("Reference") for el in node.findall(xpath) if el.get("Reference")}
        if valid_set is not None:
            # Check if anything was silently filtered out
            invalid_refs = refs - valid_set
            if invalid_refs:
                print(f"[DEBUG Warning] Filtered out invalid IDs: {invalid_refs}")
            refs &= valid_set
        return sorted(list(refs))

    # 3. Universal Constraint Extractor
    def extract_constraint(tag_name):
        results = []
        for node in root.findall(f".//Constraints/{tag_name}"):
            # Base info
            data = {
                "Name": node.get("Id"),
                "Required": node.findtext("Required") == "true",
                "Weight": node.findtext("Weight"),
                "CostFunction": node.findtext("CostFunction")
            }
            
            # Dynamically build AppliesTo based on what exists
            applies_to = []
            for xpath, (type_name, v_set) in validation_sets.items():
                refs = get_refs(node, f"AppliesTo/{xpath}", v_set)
                if refs:
                    applies_to.append({"type": type_name, "values": refs})
                
                    
            if applies_to:
                data["AppliesTo"] = applies_to
                
            # Extract Times / TimeGroups (if they exist)
            times = get_refs(node, "Times/Time")
            if times: 
                data["Times"] = times
            
            time_groups = get_refs(node, "TimeGroups/TimeGroup")
            if time_groups: 
                data["TimeGroups"] = time_groups

            # Extract scalar properties for other constraint types (SplitEvents, LimitBusy, etc.)
            scalar_fields = [
                "MinimumDuration", "MaximumDuration", "MinimumAmount", "Duration",
                "MaximumAmount", "Minimum", "Maximum"
            ]
            for scalar in scalar_fields:
                val = node.findtext(f".//{scalar}")
                if val is not None:
                    data[scalar] = int(val)
                    
            results.append(data)
        return results

    # 4. Generate your final dictionary instantly
    constraints_data = {
        "AssignTime": extract_constraint("AssignTimeConstraint"),
        "SplitEvents": extract_constraint("SplitEventsConstraint"),
        "PreferTimes": extract_constraint("PreferTimesConstraint"),
        "LinkEvents": extract_constraint("LinkEventsConstraint"),
        "SpreadEvents": extract_constraint("SpreadEventsConstraint"),
        "DistributeSplitEvents": extract_constraint("DistributeSplitEventsConstraint"),
        "AvoidClashes": extract_constraint("AvoidClashesConstraint"),
        "AvoidUnavailableTimes": extract_constraint("AvoidUnavailableTimesConstraint"),
        "ClusterBusyTimes": extract_constraint("ClusterBusyTimesConstraint"),
        "LimitIdleTimes": extract_constraint("LimitIdleTimesConstraint"),
        "LimitBusyTimes": extract_constraint("LimitBusyTimesConstraint"),
    }
    
    raw_json = json.dumps(constraints_data, indent=2)
    constraints_json = re.sub(
        r'\[\s*(\d+),\s*(\d+)\s*\]', 
        r'[\1, \2]', 
        raw_json
    )

    print("Finish constraints")

    # ---------------------------------------------------------
    # 4. GENERATE LESSON TRAITS
    # ---------------------------------------------------------
    df_lessons = pd.DataFrame(lesson_rows)
    
    df_traits = map_traits_to_target_in_memory(df_lessons)
    
    lesson_traits_csv = df_traits.to_csv(index=False)

    print("Finish traits")
    # ---------------------------------------------------------
    # RETURN OR WRITE TO DISK
    # ---------------------------------------------------------
    if return_dict:
        return {
            "time_info.json": time_info_json,
            "teacher.csv": teacher_csv,
            "student.csv": student_csv,
            "lesson_info.csv": lesson_info_csv,
            "constraints.json": constraints_json,
            "lesson_traits.csv": lesson_traits_csv,
        }

    # Fallback to local file writing
    os.makedirs(output_dir, exist_ok=True)
    with open(os.path.join(output_dir, f"{file_prefix}time_info.json"), "w", encoding="utf-8") as f:
        f.write(time_info_json)
    with open(os.path.join(output_dir, f"{file_prefix}teacher.csv"), "w", encoding="utf-8") as f:
        f.write(teacher_csv)
    with open(os.path.join(output_dir, f"{file_prefix}student.csv"), "w", encoding="utf-8") as f:
        f.write(student_csv)
    with open(os.path.join(output_dir, f"{file_prefix}lesson_info.csv"), "w", encoding="utf-8") as f:
        f.write(lesson_info_csv)
    with open(os.path.join(output_dir, f"{file_prefix}constraints.json"), "w", encoding="utf-8") as f:
        f.write(constraints_json)
    with open(os.path.join(output_dir, f"{file_prefix}lesson_traits.csv"), "w", encoding="utf-8") as f:
        f.write(lesson_traits_csv)

    print(f"[+] Direct Conversion Complete: Exported canonical CSV & JSON files to '{output_dir}/'")
    
# xhstt_to_files(
#     xml_source="datasets/Italy.xml",
# )
# xhstt_to_files(
#     xml_source="datasets/Kosovo.xml",
# )
# xhstt_to_files(
#     xml_source="datasets/Brazil.xml",
# )

def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip()) if s else ""

def files_to_xhstt(sc, status, files=None, delimiter="^"):
    """Converts CSV/JSON schedule specifications into XHSTT-compliant XML."""
    
    # ------------------------------------------------------------------
    # 0. RESOLVE FILE INPUTS
    # ------------------------------------------------------------------
    if files:
        lesson_file, teacher_file, student_file, constraint_file = files
    else:
        lesson_file = sc.LESSON_FILE
        teacher_file = sc.TEACHER_FILE
        student_file = sc.STUDENT_FILE
        constraint_file = sc.CONSTRAINT_FILE

    def load_csv_as_dicts(target):
        if isinstance(target, pd.DataFrame):
            return target.to_dict(orient="records")
        elif isinstance(target, list):
            return target
        elif isinstance(target, str):
            if os.path.exists(target):
                with open(target, mode="r", encoding="utf-8") as f:
                    return list(csv.DictReader(f))
            return list(csv.DictReader(io.StringIO(target)))
        elif hasattr(target, "read"):
            if hasattr(target, "seek"):
                target.seek(0)  # Rewind stream pointer
            content = target.read()
            if isinstance(content, bytes):
                content = content.decode("utf-8")
            return list(csv.DictReader(io.StringIO(content)))
        else:
            raise TypeError(f"Unsupported CSV input type: {type(target)}")

    def load_json_as_dict(target):
        if isinstance(target, dict):
            return target
        elif isinstance(target, str):
            if os.path.exists(target):
                with open(target, mode="r", encoding="utf-8") as f:
                    return json.load(f)
            return json.loads(target)
        elif hasattr(target, "read"):
            if hasattr(target, "seek"):
                target.seek(0)  # Rewind stream pointer
            content = target.read()
            if isinstance(content, bytes):
                content = content.decode("utf-8")
            return json.loads(content)
        else:
            raise TypeError(f"Unsupported JSON input type: {type(target)}")

    # Parse all inputs to standard native types
    lesson_data = load_csv_as_dicts(lesson_file)
    teacher_data = load_csv_as_dicts(teacher_file)
    student_data = load_csv_as_dicts(student_file)
    constraints_data = load_json_as_dict(constraint_file)
    
    event_group_set = set()
    event_to_info = {}
    student_to_info = {}
    teacher_to_info = {}
    student_resource_group_set = set()
    teacher_resource_group_set = set()

    def parse_delimited(val: str) -> list[str]:
        if not val or not isinstance(val, str):
            return []
        return [item.strip() for item in val.replace("^", ",").split(",") if item.strip()]

    # 1. Process Lesson Data
    for lesson in lesson_data:
        e_id = lesson.get("name") or lesson.get("Name")
        if not e_id:
            continue
        
        eg_list = parse_delimited(lesson.get("Groups"))
        for eg in eg_list:
            event_group_set.add(eg)
            
        event_to_info[e_id] = {
            "Teachers": [],
            "Students": [],
            "Groups": eg_list
        }


    # 2. Process Teacher Data
    for teacher in teacher_data:
        t_id = teacher.get("name") or teacher.get("Name")
        if not t_id:
            continue
        
        t_groups = parse_delimited(teacher.get("Groups"))
        for g in t_groups:
            teacher_resource_group_set.add(g)
            
        teacher_to_info[t_id] = {"Groups": t_groups}
        
        teacher_events = parse_delimited(teacher.get("Class"))
        for e_id in teacher_events:
            if e_id not in event_to_info:
                event_to_info[e_id] = {"Teachers": [], "Students": [], "Groups": [], "Duration": 1}
            if t_id not in event_to_info[e_id]["Teachers"]:
                event_to_info[e_id]["Teachers"].append(t_id)

    # 3. Process Student Data
    for student in student_data:
        s_id = student.get("name") or student.get("Name")
        if not s_id:
            continue
            
        s_groups = parse_delimited(student.get("Groups"))
        for g in s_groups:
            student_resource_group_set.add(g)
            
        student_to_info[s_id] = {"Groups": s_groups}
        
        student_events = parse_delimited(student.get("Class"))
        for e_id in student_events:
            if e_id not in event_to_info:
                event_to_info[e_id] = {"Teachers": [], "Students": [], "Groups": [], "Duration": 1}
            if s_id not in event_to_info[e_id]["Students"]:
                event_to_info[e_id]["Students"].append(s_id)

    # ------------------------------------------------------------------
    # XML BUILD
    # ------------------------------------------------------------------
    root = ET.Element("HighSchoolTimetableArchive", Id="GenericArchive")
    instances_container = ET.SubElement(root, "Instances")
    instance = ET.SubElement(instances_container, "Instance", Id="Instance1")
    metadata = ET.SubElement(instance, "MetaData")

    ET.SubElement(metadata, "Name").text = "User-generated High School Timetable Instance"
    ET.SubElement(metadata, "Contributor").text = "User"
    ET.SubElement(metadata, "Date").text = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ET.SubElement(metadata, "Country").text = "Unspecified"
    ET.SubElement(metadata, "Description").text = "Automatically generated XHSTT file based on user input"
    
    # Times & TimeGroups
    times_container = ET.SubElement(instance, "Times")
    time_groups = ET.SubElement(times_container, "TimeGroups")

    day_types = sc.day_to_idx.keys()
    reg_types = set()
    for group_name in sc.time_groups_map.keys():
        if group_name in day_types:
            continue
        reg_types.add(group_name)
        
    for day_id in day_types:
        day_elem = ET.SubElement(time_groups, "Day", Id=day_id)
        ET.SubElement(day_elem, "Name").text = day_id
    
    for reg_id in reg_types:
        reg_elem = ET.SubElement(time_groups, "TimeGroup", Id=reg_id)
        ET.SubElement(reg_elem, "Name").text = reg_id

    for time_id, groups in sc.time_id_to_time_groups.items():
        time_elem = ET.SubElement(times_container, "Time", Id=time_id)
        ET.SubElement(time_elem, "Name").text = time_id
        
        for group in groups:
            if group.name in day_types:
                ET.SubElement(time_elem, "Day", Reference=group.name)
        
        tg_container = None
        for group in groups:
            if group.name in reg_types:
                if tg_container is None:
                    tg_container = ET.SubElement(time_elem, "TimeGroups")
                ET.SubElement(tg_container, "TimeGroup", Reference=group.name)

    # Resources
    resources_container = ET.SubElement(instance, "Resources")
    resource_types_container = ET.SubElement(resources_container, "ResourceTypes")
    teacher_res_types = ET.SubElement(resource_types_container, "ResourceType", Id="Teachers")
    ET.SubElement(teacher_res_types, "Name").text = "Teacher"
    student_res_types = ET.SubElement(resource_types_container, "ResourceType", Id="Students")
    ET.SubElement(student_res_types, "Name").text = "Student"
    
    resource_groups_container = ET.SubElement(resources_container, "ResourceGroups")
    for rg_name in teacher_resource_group_set:
        te_rg_node = ET.SubElement(resource_groups_container, "ResourceGroup", Id=rg_name)
        ET.SubElement(te_rg_node, "Name").text = rg_name
        ET.SubElement(te_rg_node, "ResourceType", Reference="Teachers")
    for rg_name in student_resource_group_set:
        st_rg_node = ET.SubElement(resource_groups_container, "ResourceGroup", Id=rg_name)
        ET.SubElement(st_rg_node, "Name").text = rg_name
        ET.SubElement(st_rg_node, "ResourceType", Reference="Students")
    
    for teacher in teacher_data:
        t_id = teacher.get("name") or teacher.get("Name", "Unknown")
        t_elem = ET.SubElement(resources_container, "Resource", Id=t_id)
        ET.SubElement(t_elem, "Name").text = t_id
        ET.SubElement(t_elem, "ResourceType", Reference="Teachers")

        if teacher_to_info.get(t_id, {}).get("Groups"):
            te_rg = ET.SubElement(t_elem, "ResourceGroups")
            for group in teacher_to_info[t_id]["Groups"]:
                ET.SubElement(te_rg, "ResourceGroup", Reference=group)
    
    for student in student_data:
        s_id = student.get("name") or student.get("Name", "Unknown")
        s_elem = ET.SubElement(resources_container, "Resource", Id=s_id)
        ET.SubElement(s_elem, "Name").text = s_id
        ET.SubElement(s_elem, "ResourceType", Reference="Students")
    
        if student_to_info.get(s_id, {}).get("Groups"):
            st_rg = ET.SubElement(s_elem, "ResourceGroups")
            for group in student_to_info[s_id]["Groups"]:
                ET.SubElement(st_rg, "ResourceGroup", Reference=group)

    # Events
    events_container = ET.SubElement(instance, "Events")
    event_groups_container = ET.SubElement(events_container, "EventGroups")
    for event_group_name in event_group_set:
        eg = ET.SubElement(event_groups_container, "EventGroup", Id=event_group_name)
        ET.SubElement(eg, "Name").text = event_group_name

    for lesson in lesson_data:
        e_id = lesson.get("name") or lesson.get("Name", "Ev_Unk")
        if e_id not in event_to_info:
            continue
            
        event_elem = ET.SubElement(events_container, "Event", Id=e_id)
        ET.SubElement(event_elem, "Name").text = e_id
        ET.SubElement(event_elem, "Duration").text = str(lesson.get("Duration", 1))
        res_req_container = ET.SubElement(event_elem, "Resources")
        
        for teacher in event_to_info[e_id]["Teachers"]:
            ET.SubElement(res_req_container, "Resource", Reference=teacher) 
        for student in event_to_info[e_id]["Students"]:
            ET.SubElement(res_req_container, "Resource", Reference=student) 
        
        if event_to_info[e_id]["Groups"]: 
            local_eg_container = ET.SubElement(event_elem, "EventGroups") 
            for group in event_to_info[e_id]["Groups"]:
                ET.SubElement(local_eg_container, "EventGroup", Reference=group)

    try:
        constraints_container = ET.SubElement(instance, "Constraints")
        VALID_TARGET_TYPES = {"ResourceGroups", "Resources", "EventGroups", "Events"}
        for constraint_type in sc.CONSTRAINT_TYPES_ORDERED:
            if constraint_type not in constraints_data:
                continue
            
            constraints_list = constraints_data[constraint_type]
            if constraints_list is None:
                status.write("No constraints specified for constraint type '{}'.\n".format(constraint_type))

            if not isinstance(constraints_list, list):
                raise TypeError(f"Expected list or None for constraint type '{constraint_type}', got {type(constraints_list).__name__}")

            for idx, c_info in enumerate(constraints_list):
                if not isinstance(c_info, dict):
                    raise TypeError(f"Constraint entry at index {idx} under '{constraint_type}' must be a dict, got {type(c_info).__name__}")

                c_name = c_info.get("Name", f"{constraint_type}_{idx}")
                c_elem = ET.SubElement(constraints_container, f"{constraint_type}Constraint", Id=c_name)
                
                ET.SubElement(c_elem, "Name").text = str(c_name)
                ET.SubElement(c_elem, "Required").text = str(c_info.get("Required", True)).lower()
                ET.SubElement(c_elem, "Weight").text = str(c_info.get("Weight", 100))
                ET.SubElement(c_elem, "CostFunction").text = str(c_info.get("CostFunction", "Linear"))

                # 1. AppliesTo (Strict validation, allows None/omitted)
                applies_to = c_info["AppliesTo"]
                if not isinstance(applies_to, list):
                    raise TypeError(f"Constraint '{c_name}': 'AppliesTo' must be a list or None, got {type(applies_to).__name__}")

                applies_to_elem = ET.SubElement(c_elem, "AppliesTo")

                for target in applies_to:
                    if not isinstance(target, dict):
                        raise TypeError(f"Constraint '{c_name}' AppliesTo: Expected dict, got {type(target).__name__}")
                    
                    c_type = target["type"]
                    c_values = target["values"]
                    if c_type not in VALID_TARGET_TYPES:
                        raise ValueError(f"Constraint '{c_name}' AppliesTo: Invalid target type '{c_type}'. Expected one of {VALID_TARGET_TYPES}")

                    if not isinstance(c_values, list):
                        raise ValueError(f"Constraint '{c_name}' AppliesTo: 'values' must be a non-empty list, got {type(c_values).__name__}")

                    if c_type == "ResourceGroups":
                        rg_el = ET.SubElement(applies_to_elem, "ResourceGroups")
                        for val in c_values:
                            ET.SubElement(rg_el, "ResourceGroup", Reference=str(val))

                    elif c_type == "Resources":
                        r_el = ET.SubElement(applies_to_elem, "Resources")
                        for val in c_values:
                            ET.SubElement(r_el, "Resource", Reference=str(val))

                    elif c_type == "EventGroups":
                        eg_el = ET.SubElement(applies_to_elem, "EventGroups")
                        for val in c_values:
                            ET.SubElement(eg_el, "EventGroup", Reference=str(val))

                    elif c_type == "Events":
                        e_el = ET.SubElement(applies_to_elem, "Events")
                        for val in c_values:
                            ET.SubElement(e_el, "Event", Reference=str(val))

                # 3. TimeGroups (Optional, handles None, raises if wrong type)
                if "TimeGroups" in c_info and c_info["TimeGroups"] is not None:
                    tgs = c_info["TimeGroups"]
                    if not isinstance(tgs, list):
                        raise TypeError(f"Constraint '{c_name}': 'TimeGroups' must be a list or None, got {type(tgs).__name__}")
                    
                    tgs_el = ET.SubElement(c_elem, "TimeGroups")
                    for tg in tgs:
                        tg_el = ET.SubElement(tgs_el, "TimeGroup", Reference=str(tg))
                        if constraint_type == "SpreadEvents":
                            ET.SubElement(tg_el, "Minimum").text = str(c_info["Minimum"])
                            ET.SubElement(tg_el, "Maximum").text = str(c_info["Maximum"])

                # 4. Times (Optional, handles None, raises if wrong type)
                if "Times" in c_info and c_info["Times"] is not None:
                    times = c_info["Times"]
                    if not isinstance(times, list):
                        raise TypeError(f"Constraint '{c_name}': 'Times' must be a list or None, got {type(times).__name__}")

                    times_el = ET.SubElement(c_elem, "Times")
                    for t in times:
                        ET.SubElement(times_el, "Time", Reference=str(t))

                # 2. Limits & Durations (Skip silently if None/omitted, error if invalid non-null type)
                limit_keys = ["Duration", "Minimum", "Maximum", "MinimumDuration", "MaximumDuration", "MinimumAmount", "MaximumAmount"]
                for limit_key in limit_keys:
                    if constraint_type == "SpreadEvents" and limit_key in ["Minimum", "Maximum"]:
                        continue
                    if limit_key in c_info and c_info[limit_key] is not None:
                        val = c_info[limit_key]
                        ET.SubElement(c_elem, limit_key).text = str(val)

                    
    except Exception as e:
        status.write(f"[ERROR] Failed to process constraints: {e}")
        raise
    
    # ------------------------------------------------------------------
    # NATIVE FAST PRETTIFY
    # ------------------------------------------------------------------
    ET.indent(root, space="  ")
    pretty_xml_string = ET.tostring(root, encoding="utf-8").decode("utf-8")
    return pretty_xml_string