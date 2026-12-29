from __future__ import annotations
from datetime import datetime
import math
import os
import io
import itertools
import streamlit as st
import numpy as np
import pandas as pd
import json
from collections import defaultdict
from typing import ClassVar
from app_objects import *

#TODO: implement a per day lookup table of lesson freq

class Scheduler:
    START_TIME_STR = "08:00"
    MINUTES_PER_PERIOD = 45

    INITIAL_TEMP = 2
    MIN_TEMP = 0.01
    COOLING_RATE = 0.993
    UI_UPDATE_CYCLE = 100
    TIME_FILE = "time_info.json"
    LESSON_FILE = "lesson_info.csv"
    STUDENT_FILE = "student.csv"
    TEACHER_FILE = "teacher.csv"
    LESSON_TRAITS_FILE = "lesson_traits.csv"
    CONSTRAINT_FILE = "constraints.json"
    TEMPLATE_PREFIX = "template-"
    HONGKONG_PREFIX = "HK1-"
    ITALY_PREFIX = "IT-"
    BRAZIL_PREFIX = "BR-"
    KOSOVO_PREFIX = "KS-"
    HONGKONG_SOLUTION = "HongKong.xml"
    ITALY_SOLUTION = "Italy.xml"
    BRAZIL_SOLUTION = "Brazil.xml"
    KOSOVO_SOLUTION = "Kosovo.xml"
    
    CONSTRAINT_TYPES_ORDERED = [
        "AssignResource",
        "AssignTime",
        "SplitEvents",
        "DistributeSplitEvents",
        "Resources",
        "PreferTimes",
        "AvoidSplitAssignments",
        "SpreadEvents",
        "LinkEvents",
        "OrderEvents",
        "AvoidClashes",
        "AvoidUnavailableTimes",
        "LimitIdleTimes",
        "ClusterBusyTimes",
        "LimitBusyTimes",
        "LimitWorkload",
    ]
    CONFLICT_MATRIX = M = np.array([
        # VS    VV    AS    AV    CS    CV    RS    RV
        [0.8,  0.6,  0.6,  0.4,  0.7,  0.5,  0.4,  0.2],  # VS
        [0.6,  0.8,  0.4,  0.6,  0.5,  0.7,  0.2,  0.4],  # VV
        [0.6,  0.4,  0.8,  0.4,  0.7,  0.5,  0.4,  0.2],  # AS
        [0.4,  0.6,  0.4,  0.8,  0.5,  0.7,  0.2,  0.4],  # AV
        [0.7,  0.5,  0.7,  0.5,  0.8,  0.6,  0.6,  0.4],  # CS
        [0.5,  0.7,  0.5,  0.7,  0.6,  0.8,  0.4,  0.6],  # CV
        [0.4,  0.2,  0.4,  0.2,  0.6,  0.4,  0.8,  0.6],  # RS
        [0.2,  0.4,  0.2,  0.4,  0.4,  0.6,  0.6,  1.0],  # RV
    ])      
    
    MRT_TUPLES = [
        # 0: Language (English Lit & Comp - heavy reading, interpretation)
        (0.70, [0, 1, 0, 1, 0, 1, 1, 1]),
        # 1: Foreign Language (Chinese & CFL - working memory, translation)
        (0.75, [0, 1, 0, 1, 0, 1, 1, 1]),
        # 2: Mathematics (Algebra to Calculus - high cognitive load, abstraction)
        (0.85, [1, 1, 0, 1, 1, 1, 1, 0]),
        # 3: Sciences (Bio, Chem, Physics - heavy analysis & spatial models)
        (0.80, [1, 1, 0, 1, 1, 1, 1, 0]),
        # 4: Social Studies (History, Civics - contextual memory, analysis)
        (0.65, [1, 1, 0, 1, 1, 1, 1, 1]),
        # 5: Technology / CS (Programming, Logic, Digital Design)
        (0.75, [1, 1, 0, 1, 1, 1, 1, 0]),
        # 6: Arts (Visual Arts, Choir, Music - multi-sensory execution)
        (0.50, [1, 1, 1, 1, 1, 1, 1, 1]),
        # 7: Physical Education (Sports & Aerobics - kinesthetic focus)
        (0.30, [1, 0, 1, 1, 1, 0, 1, 0]),
    ]
    
    MRT_WEIGHTS = [16, 12, 15, 18, 13, 10, 8, 8]    
    
    BASE_RUN_OPTIONS = {
        #global options
        "Soft/Custom Weight": 10,
        "Total Iterations": 2,
        #acceptance method
        "Acceptance Method": "Best Improvement",
        #SA options
        "Starting Temperature": 2,
        "Cooling Rate": 0.9925,
        #additional options for non-exhaustive search
        "Maximum Candidates": 1000
    }

    def __init__(
        self, 
        period_to_time: dict[int, str], 
        day_to_idx: dict[str, int], 
        num_periods_by_day: list[int], 
        time_ids: list[str], 
        time_group_to_ids: dict[str, list[str]] | None = None, 
        lunch_period: int | None = None
    ) -> None:
        self.period_to_time: dict[int, str] = period_to_time
        self.day_to_idx: dict[str, int] = day_to_idx
        self.idx_to_day: dict[int, str] = {v: k for k, v in day_to_idx.items()}
        self.lunch_period: int = int(lunch_period) if lunch_period is not None else (math.floor(len(period_to_time) / 2))        
        self.num_periods_by_day: list[int] = num_periods_by_day
        self.num_periods_max: int = len(period_to_time)
        self.num_days_max: int = len(day_to_idx)
        self.ACTIVE_SCHEDULE: list[list[GlobalScheduleCell]] = []
        
        self.time_id_to_time_groups: defaultdict[str, list[TimeGroup]] = defaultdict(list)
        self.time_groups_map: dict[str, TimeGroup] = {}
        self.ui_label_to_id: dict[str, str] = {}
        self.time_obj_list: list[TimeSlot] = []
        
        # Safely iterate even if time_group_to_ids is None
        if time_group_to_ids:
            for group_id, time_id_list in time_group_to_ids.items():
                time_group = TimeGroup(group_id)
                self.time_groups_map[group_id] = time_group
                for time_id in time_id_list:
                    self.time_id_to_time_groups[time_id].append(time_group)        

        # 2. Instantiate TimeSlot objects and store 
        self.time_id_map: dict[str, TimeSlot] = {}
        for time_id in time_ids:
            group_objs: list[TimeGroup] = self.time_id_to_time_groups[time_id]
            time_obj: TimeSlot = TimeSlot(self, time_id, group_objs)
            self.time_obj_list.append(time_obj)
            self.time_id_map[time_id] = time_obj
            self.ui_label_to_id[time_obj.ui_label] = time_id
            for group in group_objs:
                group.add_times([time_obj])
                
        self.tuple_to_slot: dict[tuple[int, int], TimeSlot] = {
            (time_obj.period, time_obj.day): time_obj
            for time_obj in self.time_id_map.values()
        }
        self.fully_initialized: bool = False
        self.valid_slot_set: set[tuple[int, int]] = set()
        self.generate_bounds()
        st.write(f"Instatiated {len(self.time_obj_list)} time slots!")
        st.write(f"num periods by day: {self.num_periods_by_day}")

        #TODO: implement lookup table for lessons in the same shared date.

    def precompute_res_overlap(self):
        self.res_overlap = {l: [] for l in self.lesson_list}
        for l1, l2 in itertools.combinations(self.lesson_list, 2):
            if not l1.people_set.isdisjoint(l2.people_set):
                self.res_overlap[l1].append(l2)
                self.res_overlap[l2].append(l1)
                
    def set_global_bounds(self, num_periods: int, num_days: int) -> None:       
        self.num_periods_max = num_periods
        self.num_days_max = num_days
        self.ACTIVE_SCHEDULE = [[GlobalScheduleCell() for _ in range(num_days)] for _ in range(num_periods)]

    def is_valid_slot(self, period: int, day: int) -> bool:
        return (period, day) in self.valid_slot_set

    def class_reset(self) -> None: 
        self.ACTIVE_SCHEDULE = [
            [GlobalScheduleCell() for _ in range(self.num_days_max)] 
            for _ in range(self.num_periods_max)
        ]

    def assign_lesson(self, lesson: Lesson, new_slot_info: dict[tuple[int, int], SlotVal] = None) -> None:
        if new_slot_info is None:
            # assign from snapshot
            if lesson not in self.best_snapshot:
                err_msg = f"assign_lesson: Lesson '{lesson.name}' not found in best_snapshot."
                st.error(err_msg)
                raise KeyError(err_msg)
            
            snapshot_data = self.best_snapshot[lesson]
            # Convert snapshot list structure to dict if needed
            if isinstance(snapshot_data, list):
                new_slot_info = {
                    slot_key: (duration, penalty) 
                    for slot_key, duration, penalty in snapshot_data
                }
            else:
                new_slot_info = snapshot_data
        else:
            # assign starting penalty
            for k, dur in list(new_slot_info.items()):
                duration_val = dur[0] if isinstance(dur, (tuple, list)) else dur
                new_slot_info[k] = (duration_val, 0)
        
        # Clear existing assignments before applying new ones
        if lesson.assigned_slots_info:
            self.clear_lesson_info(lesson)

        # Track added slots specifically for character assignment
        added_slots = {}

        for (period, day), (duration, c_penalty) in new_slot_info.items():
            # Failure inside assign_lesson_to_slot will raise a RuntimeError directly
            try:
                self.assign_lesson_to_slot(lesson, period, day, duration)
            except Exception as e:
                err_msg = f"assign_lesson: Failed while placing '{lesson.name}' at P{period}D{day} (duration {duration}): {e}"
                st.error(err_msg)
                raise RuntimeError(err_msg) from e

            added_slots[(period, day)] = (duration, c_penalty)

        # Mutate and sync lesson assignment tracking structures
        lesson.assigned_slots_info = added_slots

        # Assign to people involved in the lesson
        for character in lesson.people:
            try:
                character.assign_lesson_to_character(lesson, added_slots)
            except Exception as e:
                err_msg = f"assign_lesson: Failed assigning '{lesson.name}' to person '{character.name}': {e}"
                st.error(err_msg)
                raise RuntimeError(err_msg) from e

    def assign_lesson_to_slot(self, lesson: Lesson, period: int, day: int, duration: int = 1) -> bool:
        start_key = (period, day)
        for i in range(duration):
            curr_period = period + i
            added = self.ACTIVE_SCHEDULE[curr_period][day].add_lesson(lesson)
            if not added:
                failed_msg = f"assign_lesson_to_slot: failed to assign {lesson.name} to P{period}D{day}"
                st.error(failed_msg)
                raise ValueError(failed_msg)
            curr_key = (curr_period, day)
            lesson.assigned_slots_set.add(curr_key)
            lesson.slot_to_start[curr_key] = start_key

    def clear_lesson_info(self, lesson: Lesson) -> None:
        if not lesson.assigned_slots_info:
            return
        
        for character in lesson.teachers | lesson.students:
            try:
                character.remove_lesson_from_character(lesson)
            except Exception:   
                pass

        for (period, day), (duration, _) in lesson.assigned_slots_info.items():
            self.discard_from_slot(lesson, period, day, duration)
            
        lesson.assigned_slots_info = {}
        lesson.assigned_slots_set = set()
        lesson.slot_to_start = {}
        lesson.total_custom_penalty = 0

    def discard_from_slot(self, lesson: Lesson, period: int, day: int, duration: int = 1) -> bool:
        for i in range(duration):
            curr_period = period + i
            removed = self.ACTIVE_SCHEDULE[curr_period][day].remove_lesson(lesson)
            if not removed:
                failed_msg="failed to remove slot from active schedule"
                st.error(failed_msg)
                raise ValueError(failed_msg)

    def generate_bounds(self):
        """
        Initializes valid slots and global schedule bounds based on periods and days count.
        """        
        for p_idx in range(len(self.period_to_time)):
            for day in self.day_to_idx.keys():
                day_periods = self.num_periods_by_day[day] if isinstance(self.num_periods_by_day, dict) else self.num_periods_by_day[self.day_to_idx[day]]
                if p_idx < day_periods:
                    d_idx = self.day_to_idx[day]
                    self.valid_slot_set.add((p_idx, d_idx))
        self.valid_slot_list = sorted(list(self.valid_slot_set))
        
        num_periods = max(self.num_periods_by_day.values()) if isinstance(self.num_periods_by_day, dict) else max(self.num_periods_by_day)
        num_days = len(self.day_to_idx)
        self.set_global_bounds(num_periods, num_days)

    def initialize_scheduler(self, lesson_list, student_list, teacher_list, lesson_name_map, constraint_list=None):
        self.lesson_list = [l for l in lesson_list]
        self.student_list = student_list if student_list is not None else []
        self.teacher_list = teacher_list if teacher_list is not None else []
        self.modified_people = set() 
        
        self.movable_lessons = list([l for l in self.lesson_list if l.movable]) 
        self.movable_lessons_set = set(self.movable_lessons) 
        st.write(f"{len(self.movable_lessons)}/{len(self.lesson_list)} lessons marked as movable.")
        
        self.constraint_list = constraint_list if constraint_list is not None else []
        self.constraint_types = set([c.type for c in self.constraint_list])
        self.constraint_history = {}
        self.lesson_name_map = lesson_name_map        
        self.temp = self.INITIAL_TEMP
        self.swap_slots_set = set()

        self.start_snapshot = {}
        self.best_snapshot = {}
        
        self.status_container = st.status("Initializing Solver...", expanded=True)
        self.ui_metrics_placeholder = None
        with self.status_container:
            self.local_progress = None
            
        self.rejection_stats = {
            "teacher_clash": 0,
            "hard_": 0,
            "allowance_exceeded": 0,
            "problematic_lessons": {} 
        }
        
        self.moved_lesson_tabu = {lesson: 0 for lesson in self.lesson_list}
        
        self.fully_initialized = True        
        self.base_penalty_breakdown = {}       
        self.best_penalty_breakdown = {}
        self.custom_base_penalty = {}
        
        self.combined_pair_cost = {}
        self.sleep_penalty_by_lesson_period = {}
        self.lunch_penalty_by_lesson_period = {}
        self.time_penalty_by_lesson_period = {}
        
        self.res_overlap = {}
        self.precompute_res_overlap()
        
        self.TIME_PENALTY_WEIGHT = 0.7
        self.ORDER_PENALTY_WEIGHT = 1 - self.TIME_PENALTY_WEIGHT
        
    def get_master_clash_report(self):   
        self.clash_report = {
            "student": [],
            "teacher": []
        }
        self.total_clashes = 0
        
        target_groups = [
            (self.student_list, "student"), 
            (self.teacher_list, "teacher")
        ]
        
        for entity_list, report_key in target_groups:
            for person in entity_list:
                for p_idx, row in enumerate(person.schedule):
                    for d_idx, cell in enumerate(row):
                        lessons = cell.lessons
                        num_lessons = len(lessons)
                        if num_lessons > 1:
                            class_names = [l.name for l in lessons]
                            conflict_str = "/".join(class_names)
                            
                            self.clash_report[report_key].append({
                                "Name": person.name,
                                "Slot": (p_idx, d_idx),
                                "Conflicting Classes": conflict_str,
                                "Total Classes": num_lessons
                            })
                            self.total_clashes += (num_lessons - 1)
        
        if self.total_clashes == 0:
            st.toast("No schedule clashes found!")
        
        return self.clash_report
        
    def save_best_snapshot(self):
        self.best_snapshot = {}
        for l in self.lesson_list:
            self.best_snapshot[l] = []
            for slot_key, info in l.assigned_slots_info.items():
                duration, penalty = info
                self.best_snapshot[l].append((slot_key, duration, penalty))

    def precompute_period_penalties(self): 
        #time from waking to school 
        delta_sleep = 1.5
        #time constant for sleep decay
        tau_sleep = 1.17
        #normalize so sleep effects start at 1 in period 1.
        sleep_norm = math.exp(-delta_sleep / tau_sleep)
        
        #lunch onset
        delta_lunch = 0.25
        tau_lunch = 0.438
        
        period_duration_hours = getattr(self, 'period_duration_hours', 1.0)
        num_periods = len(self.period_to_time)

        # Initialize all three nested dictionary structures with matching dimensions [lesson.name][period]
        self.sleep_penalty_by_lesson_period = {}
        self.lunch_penalty_by_lesson_period = {}
        self.time_penalty_by_lesson_period = {}

        for l in self.lesson_list:
            if not l.students:
                continue
            if not l.movable:
                continue

            lesson_name = l.name
            pen_weight = l.cognitive_effort * len(l.students)

            self.sleep_penalty_by_lesson_period[lesson_name] = {}
            self.lunch_penalty_by_lesson_period[lesson_name] = {}
            self.time_penalty_by_lesson_period[lesson_name] = {}

            for p in range(num_periods):
                #base sleep penalty (0-based, no p-1)
                t_sleep = delta_sleep + (p * period_duration_hours)
                p_sleep = math.exp(-t_sleep / tau_sleep)
                
                #scale penalty by weight.
                sleep_penalty = (p_sleep / sleep_norm) * pen_weight * self.TIME_PENALTY_WEIGHT
                self.sleep_penalty_by_lesson_period[lesson_name][p] = sleep_penalty

                #time elapsed since lunch
                t_lunch = (p - self.lunch_period) * period_duration_hours
                if t_lunch > delta_lunch:
                    lunch_factor = (t_lunch - delta_lunch) / tau_lunch 
                    p_lunch = lunch_factor * math.exp(1 - lunch_factor)
                else:
                    p_lunch = 0.0
                    
                #scaled lunch penalty for (lesson, period)
                lunch_penalty = p_lunch * pen_weight * self.TIME_PENALTY_WEIGHT
                self.lunch_penalty_by_lesson_period[lesson_name][p] = lunch_penalty

                #sum the two penalties
                self.time_penalty_by_lesson_period[lesson_name][p] = (sleep_penalty + lunch_penalty)
    
    def precompute_pairwise_interference(self):        
        vectors = {l.name: np.array(l.res_vector) for l in self.lesson_list}
        self.pairwise_interference = defaultdict(dict)
        
        for i in range(len(self.lesson_list)):
            l1 = self.lesson_list[i]
            if not l1.movable:
                continue
            d_a = vectors[l1.name]
            
            for j in range(i + 1, len(self.lesson_list)):
                l2 = self.lesson_list[j]
                if not l2.movable:
                    continue
                d_b = vectors[l2.name]
                
                #normalized interference
                norm_factor = min(float(d_a @ self.CONFLICT_MATRIX @ d_a), float(d_b @ self.CONFLICT_MATRIX @ d_b))
                interference_score = float(d_a @ self.CONFLICT_MATRIX @ d_b) / norm_factor 
                if interference_score < 0.7:
                    interference_score = 0
                if interference_score > 1.0:
                    interference_score = 1 
                self.pairwise_interference[l1.name][l2.name] = interference_score * self.ORDER_PENALTY_WEIGHT
                self.pairwise_interference[l2.name][l1.name] = interference_score * self.ORDER_PENALTY_WEIGHT

        self.combined_pair_cost = defaultdict(dict)
        for i in range(len(self.lesson_list)):
            l1 = self.lesson_list[i]
            if not l1.students:
                continue
            if not l1.movable:
                continue
                
            for j in range(i + 1, len(self.lesson_list)):
                l2 = self.lesson_list[j]
                if not l2.students or l1.students.isdisjoint(l2.students):
                    continue
                if not l2.movable:
                    continue    
                
                overlap = len(l1.students.intersection(l2.students))
                sim = self.pairwise_interference[l1.name][l2.name]
                cost = overlap * sim
                
                if cost > 0:
                    self.combined_pair_cost[l1.name][l2.name] = cost
                    self.combined_pair_cost[l2.name][l1.name] = cost

        self.pairwise_interference = dict(self.pairwise_interference)
        self.combined_pair_cost = dict(self.combined_pair_cost)

    def reset_objects(self):
        for obj in self.student_list + self.teacher_list + self.lesson_list:
            obj.reset()
        
    def apply_snapshot(self, apply_origin):
        self.class_reset()
        self.reset_objects()  
        fully_assigned_lessons = set()
        swap_slots_set = set()
        try:
            for lesson in self.lesson_list:
                if apply_origin:
                    slot_info_list = self.start_snapshot[lesson]
                else:
                    slot_info_list = self.best_snapshot[lesson]                
                full_slots_map = {ts: (duration, c_penalty) for ts, duration, c_penalty in slot_info_list}
                for ts, duration, _ in slot_info_list:
                    if lesson.movable and lesson.students:
                        swap_slots_set.add((lesson, (ts[0], ts[1]), duration))
                if full_slots_map:
                    self.assign_lesson(lesson, full_slots_map)
                # Check overall assignment status across all lessons
                if len(lesson.assigned_slots_set) == lesson.duration and lesson.duration > 0:
                    fully_assigned_lessons.add(lesson)
                else:
                    st.warning(f"⚠️ {lesson.name} is not fully assigned! ({len(lesson.assigned_slots_set)}/{lesson.duration} slots)")

            self.swap_slots_set = swap_slots_set
            st.write(f"{len(fully_assigned_lessons)}/{len(self.lesson_list)} fully assigned!")
        except KeyError as e:
            st.warning(f"No improvement.")
            #applies original snapshot
            self.class_reset()
            self.reset_objects()
            self.apply_snapshot(apply_origin=True)

    @classmethod 
    def set_hyperparameters(cls, full_attempts, cooling_rate, randomness_factor):
        cls.COOLING_RATE = cooling_rate
        cls.RANDOMNESS_FACTOR = randomness_factor
        
    @classmethod
    def get_est_time(cls):
        return f"{0} seconds"
    
    @staticmethod
    def parse_file_data(file_input, format_type="json"):
        if file_input is None:
            return None

        format_type = format_type.lower()

        try:
            if isinstance(file_input, str) and os.path.exists(file_input):
                if not os.path.exists(file_input):
                    raise FileNotFoundError(f"File not found at path: '{file_input}'")
                if os.path.getsize(file_input) == 0:
                    raise ValueError(f"Empty file: '{file_input}'")
                with open(file_input, "r", encoding="utf-8") as f:
                    content = f.read()

            elif hasattr(file_input, "read"):
                if hasattr(file_input, "seek"):
                    file_input.seek(0)
                content = file_input.read()
                if isinstance(content, bytes):
                    content = content.decode("utf-8")

            elif isinstance(file_input, bytes):
                content = file_input.decode("utf-8")

            elif isinstance(file_input, (dict, list, pd.DataFrame)):
                return file_input
            else:
                content = str(file_input)
                
            if not content or not content.strip():
                raise ValueError("Data content is empty or contains only whitespace.")

            if format_type == "json":
                return json.loads(content)
            elif format_type == "csv":
                return pd.read_csv(io.StringIO(content))
            else:
                raise ValueError(f"Unsupported format type: '{format_type}'")

        except Exception as e:
            raise ValueError(f"Failed to parse data as {format_type.upper()}: {e}")

    @classmethod
    def load_local_files(cls, dataset):
        prefixes = {
            "Hong Kong": getattr(cls, "HONGKONG_PREFIX", ""),
            "Kosovo": getattr(cls, "KOSOVO_PREFIX", ""),
            "Brazil": getattr(cls, "BRAZIL_PREFIX", ""),
            "Italy": getattr(cls, "ITALY_PREFIX", "")
        }
        
        solutions = {
            "Hong Kong": getattr(cls, "HONGKONG_SOLUTION", ""),
            "Kosovo": getattr(cls, "KOSOVO_SOLUTION", ""),
            "Brazil": getattr(cls, "BRAZIL_SOLUTION", ""),
            "Italy": getattr(cls, "ITALY_SOLUTION", "")
        }
                
        prefix = f"sample_data/{prefixes[dataset]}"
        file_specs = [
            ("time_data", cls.TIME_FILE, "json"),
            ("lesson_data", cls.LESSON_FILE, "csv"),
            ("student_data", cls.STUDENT_FILE, "csv"),
            ("teacher_data", cls.TEACHER_FILE, "csv"),
            ("lesson_traits_data", cls.LESSON_TRAITS_FILE, "csv"),
            ("constraint_data", cls.CONSTRAINT_FILE, "json"),
        ]

        try:
            parsed_data = {
                key: cls.parse_file_data(f"{prefix}{file_path}", fmt)
                for key, file_path, fmt in file_specs
            }
            
            solution_path = f"datasets/{solutions[dataset]}"
            return parsed_data, solution_path
            
        except Exception as e:
            raise RuntimeError(f"Failed to load local test files: {e}")


    @staticmethod
    def display_master_schedule(saved_schedule) -> list:
        if not saved_schedule or saved_schedule == []:
            return [["N/A\n"]]        
        result = []
        for row in saved_schedule:
            display_row = []
            for cell in row:
                if cell is None:
                    display_row.append("N/A\n")
                elif hasattr(cell, 'lessons') and cell.lessons:
                    display_row.append(cell.get_display_text())
                else:
                    display_row.append("N/A\n")
            result.append(display_row)
        return result
    

    



# --- HELPER: Conflict Reporter ---
def check_user_lessons(a):
    return True

def check_user_students(a):    
    return True

def check_user_teachers(a):    
    return True
    