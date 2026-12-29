import csv
import io
import json
import re
import time
import pandas as pd
import streamlit as st
from app_constraints import *
from app_convert_xhstt import map_traits_to_target_in_memory
from app_objects import *
from app_scheduler import Scheduler

def normalize_class_token(token: str):
    return token

def _load_dataframe(input_data):
    if input_data is None:
        return pd.DataFrame()
    if (
        isinstance(input_data, pd.DataFrame)
        or type(input_data).__name__ == "DataFrame"
    ):
        return input_data.copy()

    if hasattr(input_data, "seek"):
        try:
            input_data.seek(0)
        except Exception:
            pass

    return pd.read_csv(input_data, skip_blank_lines=True)


def apply_time_data(time_data):
    days = time_data["days"]
    day_to_idx = {day: idx for idx, day in enumerate(days)}
    num_periods_by_day = time_data["num_periods_by_day"]
    period_to_time_dict = time_data["period_to_time"]
    time_groups_info = time_data["time_groups"]
    lunch_period = time_data.get("lunch_period")  # Optional parameter
    
    period_to_time = {}
    for k, v in period_to_time_dict.items():
        period_to_time[int(k) - 1] = v
    
    time_ids = []
    time_group_to_ids = {}
    for day in days:
        time_group_to_ids[day] = []
        for period in range(1, num_periods_by_day[day] + 1):
            time_ids.append(f"{day}_{period}")
            time_group_to_ids[day].append(f"{day}_{period}")

    for time_group_name, slots in time_groups_info.items():
        time_group_to_ids[time_group_name] = slots

    print(f"[DEBUG] Configured {len(time_ids)} time slots across {len(days)} days.")

    return True, Scheduler(
        period_to_time=period_to_time,
        day_to_idx=day_to_idx,
        num_periods_by_day=num_periods_by_day,
        time_ids=time_ids,
        time_group_to_ids=time_group_to_ids,
        lunch_period=lunch_period,
    )


def process_data(
    sc: Scheduler,
    student_file: str | pd.DataFrame,
    teacher_file: str | pd.DataFrame,
    lesson_file: str | pd.DataFrame,
    lesson_to_traits: str | pd.DataFrame | None,
    constraint_file: dict,
    delimiter="^",
):
    start_time = time.time()

    def log(msg):
        elapsed = time.time() - start_time
        full_msg = f"[{elapsed:.2f}s] {msg}"
        print(full_msg)

    def parse_tokens(val):
        if pd.isna(val) or val is None:
            return []
        if isinstance(val, list):
            return [
                str(x).strip() for x in val if str(x).strip() not in ("nan", "")
            ]
        s = str(val).strip()
        if not s or s == "nan":
            return []
        return [
            t.strip() for t in s.split(delimiter) if t.strip() not in ("nan", "")
        ]

    # -------------------------------------------------------------------------
    # 2. LOAD & CLEAN DATA
    # -------------------------------------------------------------------------
    try:
        students_df = _load_dataframe(student_file)
        teachers_df = _load_dataframe(teacher_file)
        lessons_df = _load_dataframe(lesson_file)

        log(f"[DEBUG] Loaded DataFrames - Students: {students_df.shape}, Teachers: {teachers_df.shape}, Lessons: {lessons_df.shape}")

        for df in [students_df, teachers_df, lessons_df]:
            for col in ["Name", "Class", "Groups"]:
                if col in df.columns:
                    df[col] = (
                        df[col]
                        .astype(str)
                        .replace({"nan": "", "None": "", "<NA>": ""})
                    )

        for df in [students_df, teachers_df]:
            df["Class"] = df["Class"].apply(parse_tokens)
            df["Groups"] = df["Groups"].apply(parse_tokens)
        lessons_df["Groups"] = lessons_df["Groups"].apply(parse_tokens)

        if "Movable" in lessons_df.columns:
            lessons_df["Movable"] = lessons_df["Movable"].apply(
                lambda x: (
                    #default to true if not filled
                    False if x and str(x).strip().lower() == "n" else True
                )
            )
        else: 
            lessons_df["Movable"] = True

        lessons_df["Name"] = lessons_df["Name"].apply(
            lambda x: (
                normalize_class_token(x)
                if pd.notna(x) and str(x) != "nan"
                else x
            )
        )
        students_df["Class"] = students_df["Class"].apply(
            lambda lst: [normalize_class_token(c) for c in lst]
        )
        teachers_df["Class"] = teachers_df["Class"].apply(
            lambda lst: [normalize_class_token(c) for c in lst]
        )
        
        lesson_to_pool_list = {}
        lesson_to_effort = {}
        default_vector_keys = ["VS", "VV", "AS", "AV", "CS", "CV", "RS", "RV"]

        if lesson_to_traits is not None:
            traits_df: pd.DataFrame = (
                _load_dataframe(lesson_to_traits)
            )
        else:
            st.toast("Generating traits randomly...")        
            traits_df: pd.DataFrame = map_traits_to_target_in_memory(lessons_df) 
        
        if len(traits_df) > 0:
            for _, row in traits_df.iterrows():
                class_name = str(row["Name"]).strip()
                lesson_to_pool_list[class_name] = [
                    row[k] for k in default_vector_keys if k in row
                ]
                lesson_to_effort[class_name] = row.get("CogEffort", 1)

        # -------------------------------------------------------------------------
        # 3. BUILD DOMAIN GROUPS & ENTITIES
        # -------------------------------------------------------------------------
        unique_people_groups = (
            pd.concat([teachers_df["Groups"], students_df["Groups"]])
            .explode()
            .dropna()
            .unique()
        )
        people_groups_map = {g: PersonGroup(g) for g in unique_people_groups}
        log(f"[DEBUG] Parsed {len(people_groups_map)} unique person groups.")

        student_list = []
        for _, row in students_df.iterrows():
            t = Student(
                sc.num_periods_max,
                sc.num_days_max,
                row["Name"],
                [people_groups_map[g] for g in row["Groups"] if g in people_groups_map]
            )
            student_list.append(t)
            for group in t.groups:
                group.add_students([t])
        
        teacher_list = []
        for _, row in teachers_df.iterrows():
            t = Teacher(
                sc.num_periods_max,
                sc.num_days_max,
                row["Name"],
                [people_groups_map[g] for g in row["Groups"] if g in people_groups_map]
            )
            teacher_list.append(t)
            for group in t.groups:
                group.add_teachers([t])
         
        student_map = {s.name: s for s in student_list}
        teacher_map = {t.name: t for t in teacher_list}

        class_to_students = {}
        for student, classes in zip(student_list, students_df["Class"]):
            for c in classes:
                class_to_students.setdefault(c, []).append(student)

        class_to_teachers = {}
        for teacher, classes in zip(teacher_list, teachers_df["Class"]):
            for c in classes:
                class_to_teachers.setdefault(c, []).append(teacher)

        unique_lesson_groups = (
            lessons_df["Groups"].explode().dropna().unique()
        )        
        lesson_groups_map = {g: EventGroup(g) for g in unique_lesson_groups}
        log(f"[DEBUG] Parsed {len(lesson_groups_map)} unique lesson groups.")

        lesson_list = []
        for idx, row in lessons_df.iterrows():
            c_name = row["Name"]
            lesson_groups = [
                lesson_groups_map[g]
                for g in row["Groups"]
                if g in lesson_groups_map
            ]

            new_lesson = Lesson(
                name=c_name,
                duration=row["Duration"],
                credits=row.get("Credits", 0),
                movable=bool(row["Movable"]) if isinstance(row["Movable"], int) else True,
                teachers=class_to_teachers[c_name],
                students=class_to_students.get(c_name, []),
                res_vector=lesson_to_pool_list[c_name],
                cognitive_effort=lesson_to_effort[c_name],
                groups=set(lesson_groups),
            )
            lesson_list.append(new_lesson)
            
            for g in lesson_groups:
                g.add_events([new_lesson])

        lesson_map = {l.name: l for l in lesson_list}
        log(f"[DEBUG] Registered {len(lesson_list)} total lessons ({len(lesson_map)} unique names in lesson_map).")

        for student, classes in zip(student_list, students_df["Class"]):
            student.add_to_lesson_list(
                [lesson_map[c] for c in classes if c in lesson_map]
            )

        for teacher, classes in zip(teacher_list, teachers_df["Class"]):
            teacher.add_to_lesson_list(
                [lesson_map[c] for c in classes if c in lesson_map]
            )

        # -------------------------------------------------------------------------
        # 4. PARSE CONSTRAINTS
        # -------------------------------------------------------------------------
        parsed_constraints = []

        def parse_event_targets(c):
            events, event_groups = [], []
            for target in c["AppliesTo"]:
                ttype, tvals = target["type"], target["values"]

                if not isinstance(tvals, list):
                    log(f"[DEBUG WARNING] 'values' field is not a list ({type(tvals)}): {tvals}")

                if ttype == "Events":
                    for v in tvals:
                        if isinstance(v, list):
                            log(f"[DEBUG ERROR] Element in 'Events' tvals is a list: {v}")
                        if v in lesson_map:
                            events.append(lesson_map[v])
                        else:
                            log(f"[DEBUG WARNING] Event '{v}' not found in lesson_map")
                elif ttype == "EventGroups":
                    for v in tvals:
                        if isinstance(v, list):
                            log(f"[DEBUG ERROR] Element in 'EventGroups' tvals is a list: {v}")
                        if v in lesson_groups_map:
                            event_groups.append(lesson_groups_map[v])
                        else:
                            log(f"[DEBUG WARNING] EventGroup '{v}' not found in lesson_groups_map")
            return events, event_groups

        def parse_person_targets(c):
            teachers, students, person_groups = set(), set(), set()
            for target in c["AppliesTo"]:
                ttype, tvals = target["type"], target["values"]
                if ttype == "Resources":
                    students.update(
                        student_map[v] for v in tvals if v in student_map
                    )
                    teachers.update(
                        teacher_map[v] for v in tvals if v in teacher_map
                    )
                elif ttype in ("ResourceGroups", "PersonGroups"):
                    person_groups.update(
                        people_groups_map[g]
                        for g in tvals
                        if g in people_groups_map
                    )
            return list(teachers), list(students), list(person_groups)

        def parse_times(c):
            raw_times = []
            for t in c.get("Times", []):
                if t in sc.time_id_map:
                    slot = sc.time_id_map[t]
                    # Extract raw (period, day) tuple from TimeSlot object or existing tuple
                    if hasattr(slot, "period") and hasattr(slot, "day"):
                        raw_times.append((slot.period, slot.day))
                    elif isinstance(slot, tuple):
                        raw_times.append(slot)
                    else:
                        raw_times.append(slot)

            time_groups = [
                sc.time_groups_map[g]    
                for g in c.get("TimeGroups", [])
                if g in sc.time_groups_map
            ]
            return raw_times, time_groups

        def get_base_kwargs(c):
            return {
                "name": c["Name"],
                "required": c.get("Required", False),
                "weight": int(c.get("Weight", 1)),
                "cost_function": c.get("CostFunction", "Linear"),
            }

        def build_constraint(c_type, c):
            base = get_base_kwargs(c)
            evs, ev_grps = parse_event_targets(c)
            tch, std, p_grps = parse_person_targets(c)

            if c_type == "AssignTime":
                return AssignTime(
                    **base,
                    linked_events=evs,
                    linked_event_groups=ev_grps,
                )

            elif c_type == "PreferTimes":
                times, t_grps = parse_times(c)
                return PreferTimes(
                    **base,
                    times=times,
                    time_groups=t_grps,
                    linked_events=evs,
                    linked_event_groups=ev_grps,
                    duration=c.get("Duration"),
                )

            elif c_type == "SplitEvents":
                return SplitEvents(
                    **base,
                    minimum_duration=int(c.get("MinimumDuration", 1)),
                    maximum_duration=int(c.get("MaximumDuration", 999)),
                    minimum_amount=int(c.get("MinimumAmount", 1)),
                    maximum_amount=int(c.get("MaximumAmount", 999)),
                    linked_events=evs,
                    linked_event_groups=ev_grps,
                )

            elif c_type == "LinkEvents":
                return LinkEvents(
                    **base,
                    linked_events=evs,
                    linked_event_groups=ev_grps,
                )

            elif c_type == "SpreadEvents":
                time_groups = [
                    sc.time_groups_map[g]    
                    for g in c.get("TimeGroups", [])
                    if g in sc.time_groups_map
                ]
                return SpreadEvents(
                    **base,
                    time_groups_list=time_groups,
                    minimum=int(c["Minimum"]),
                    maximum=int(c["Maximum"]),
                    linked_event_groups=ev_grps,
                )
                

            elif c_type == "DistributeSplitEvents":
                return DistributeSplitEvents(
                    **base,
                    minimum=int(c["Minimum"]),
                    maximum=int(c["Maximum"]),
                    linked_events=evs,
                    linked_event_groups=ev_grps,
                    duration=c.get("Duration"),
                )

            elif c_type == "AvoidClashes":
                return AvoidClashes(
                    **base,
                    linked_teachers=tch,
                    linked_students=std,
                    linked_person_groups=p_grps,
                )

            elif c_type == "AvoidUnavailableTimes":
                times, t_grps = parse_times(c)
                return AvoidUnavailableTimes(
                    **base,
                    times=times,
                    time_groups=t_grps,
                    linked_teachers=tch,
                    linked_students=std,
                    linked_person_groups=p_grps,
                )

            elif c_type in (
                "ClusterBusyTimes",
                "LimitIdleTimes",
                "LimitBusyTimes",
            ):
                cls_map = {
                    "ClusterBusyTimes": ClusterBusyTimes,
                    "LimitIdleTimes": LimitIdleTimes,
                    "LimitBusyTimes": LimitBusyTimes,
                }
                time_groups = [sc.time_groups_map[g] for g in c["TimeGroups"] if g in sc.time_groups_map]
                return cls_map[c_type](
                    **base,
                    time_groups_list=time_groups,
                    minimum=int(c["Minimum"]),
                    maximum=int(c["Maximum"]),
                    linked_teachers=tch,
                    linked_students=std,
                    linked_person_groups=p_grps,
                )

            log(f"[DEBUG WARNING] Unknown constraint type: {c_type}")
            return None

        log(f"[DEBUG] Processing {len(constraint_file)} constraint categories from JSON...")
        for c_type, c_list in constraint_file.items():
            if not isinstance(c_list, list):
                log(f"[DEBUG WARNING] Constraint group '{c_type}' is not a list.")
                continue
            for c in c_list:
                obj = build_constraint(c_type, c)
                if obj is not None:
                    valid, msg = obj.validate(sc)
                    if not valid:
                        log(f"[DEBUG ERROR] Validation failed on {c_type} [{obj.name}]: {msg}")
                        return (
                            False,
                            f"{c_type} [{obj.name}] Validation Error: {msg}",
                        )
                    parsed_constraints.append(obj)

        for constraint in parsed_constraints:
            constraint.apply_to_schedule()

        log(
            f"Processing finished in {time.time() - start_time:.2f}s with"
            f" {len(parsed_constraints)} active constraints."
        )
        return True, (
            lesson_list,
            student_list,
            teacher_list,
            lesson_map,
            student_map,
            teacher_map,
            parsed_constraints,
        )

    except Exception as e:
        st.error(f"❌ FATAL ERROR IN PROCESS_DATA: {type(e).__name__} - {e}")
        import traceback

        log(f"[DEBUG EXCEPTION TRACEBACK]\n{traceback.format_exc()}")
        raise e

def validate_data(student_list, teacher_list, lesson_list):
    return 0, ""