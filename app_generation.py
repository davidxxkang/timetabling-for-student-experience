from __future__ import annotations
from re import S
import streamlit as st
import pandas as pd
import io
import copy
import csv
import os
import math
import random
import time
from app_objects import Person, Student, Teacher, Lesson, TimeSlot
from app_scheduler import *
from app_utils import *
from app_constraints import *
from collections import deque

EPSILON = 1e-9

def check_slot(new_slot: TimeSlot,
               lesson: Lesson,
               prev_slot: TimeSlot,
               duration: int,
               sc,
               swap_lesson: Lesson | None = None,
               verbose: bool = False,
               transition_data = None,
               collect_all_violations: bool = False) -> tuple[bool, str]:
    p = new_slot.period
    d = new_slot.day
    new_slot_tuple = (p, d)
    prev_slot_tuple = (prev_slot.period, prev_slot.day)
    prev_slot_tuples = {(prev_slot.period + i, prev_slot.day) for i in range(duration)}
    new_slot_tuples = {(p + i, d) for i in range(duration)}

    #check bounds and identity
    if any(not sc.is_valid_slot(slot[0], slot[1]) for slot in new_slot_tuples) or new_slot == prev_slot:
        return False, "InvalidBoundsOrIdenticalSlot"

    #check internal conflicts
    other_slots = lesson.assigned_slots_set - prev_slot_tuples
    if new_slot_tuples.intersection(other_slots):
        return False, "SelfCollision"

    sim_start_slots = (set(lesson.assigned_slots_info.keys()) - {prev_slot_tuple}) | {new_slot_tuple}
    sim_slots = (lesson.assigned_slots_set - prev_slot_tuples) | new_slot_tuples

    sim_start_slots_swap = set()
    sim_slots_swap = set()

    #check slot conflicts
    if swap_lesson:
        if new_slot_tuple not in swap_lesson.assigned_slots_info:
            return False, "SwapValidation"

        swap_duration = swap_lesson.assigned_slots_info[new_slot_tuple][0]
        if duration != swap_duration:
            return False, "SwapValidation"
        
        sim_start_slots_swap = (
            set(swap_lesson.assigned_slots_info.keys()) - {new_slot_tuple}
        ) | {prev_slot_tuple}
        sim_slots_swap = (
            swap_lesson.assigned_slots_set - new_slot_tuples
        ) | prev_slot_tuples

    if "PreferTimes" in lesson.constraints:
        for c in lesson.constraints["PreferTimes"]:
            if c.required and isinstance(c, PreferTimes):
                #ensure that both the previous and new slots 
                #are in the preferred times
                if (
                    prev_slot_tuple in c.times
                    and new_slot_tuple not in c.times
                    and c.required
                ):
                    return False, "XHSTT-Constraint"

    if "SplitEvents" in lesson.constraints:
        for c in lesson.constraints["SplitEvents"]:
            if c.required and isinstance(c, SplitEvents):
                new_dur = duration

                prev_ptr = 1
                
                #considers duration if placed AFTER its own slot.
                while (p - prev_ptr, d) in sim_slots:
                    new_dur += 1
                    prev_ptr += 1
                    if p - prev_ptr < 0:
                        break

                next_ptr = 0
                #considers duration if placed BEFORE its own slot.
                while (p + duration + next_ptr, d) in sim_slots:
                    new_dur += 1
                    next_ptr += 1
                    if not sc.is_valid_slot(p + duration + next_ptr, d):
                        break

                #considers total count of blocks
                new_count = len(sim_start_slots)
                prev_dur_dev, prev_amt_dev = c.raw_pen_map[lesson]
                
                new_dur_dev = 0
                #duration checks
                if new_dur > c.maximum_duration:
                    new_dur_dev = new_dur - c.maximum_duration
                elif new_dur < c.minimum_duration and new_dur > 0:
                    new_dur_dev = c.minimum_duration - new_dur

                if new_dur_dev > prev_dur_dev:
                    return False, "XHSTT-Constraint"

                new_amt_dev = 0
                
                #amount checks
                if new_count > c.maximum_amount:
                    new_amt_dev = new_count - c.maximum_amount
                elif new_count < c.minimum_amount:
                    new_amt_dev = c.minimum_amount - new_count

                if new_amt_dev > prev_amt_dev:
                    return False, "XHSTT-Constraint"

    if "SpreadEvents" in lesson.constraints:
        for c in lesson.constraints["SpreadEvents"]:
            if c.required and isinstance(c, SpreadEvents):
                relevant_groups = [
                    eg for eg in c.event_groups
                    if lesson in eg.lessons_set
                ]

                for eg in relevant_groups:
                    simulated_occ = 0

                    for tg_tuple in c.time_groups:
                        tg_slots = tg_tuple[0]

                        for l in eg.lessons:
                            if l == lesson:
                                occ_slots = sim_slots
                            elif l == swap_lesson:
                                occ_slots = sim_slots_swap
                            else:
                                occ_slots = l.assigned_slots_set

                            if occ_slots.intersection(tg_slots):
                                simulated_occ += 1

                    prev_occ_diff = c.raw_pen_map.get(eg, 0)
                    occ_diff = 0

                    if simulated_occ > c.maximum:
                        occ_diff = simulated_occ - c.maximum
                    elif simulated_occ < c.minimum:
                        occ_diff = c.minimum - simulated_occ

                    if occ_diff > prev_occ_diff:
                        return False, "XHSTT-Constraint"

    #person level constraints
    for person in lesson.people:
        #generate the busy slots of the person after the transformation         
        if swap_lesson and person in swap_lesson.people_set:
            simulated_busy = person.busy_times_set
        else:
            simulated_busy = (
                person.busy_times_set - prev_slot_tuples
            ) | new_slot_tuples

        for c in person.constraints.get("AvoidUnavailableTimes", []):
            if c.required and isinstance(c, AvoidUnavailableTimes):
                #check overlap into unavailable times
                new_violations = len(c.times & simulated_busy)
                prev_violations = c.raw_pen_map.get(person, 0)

                if new_violations > prev_violations:
                    return False, "XHSTT-Constraint"

        for c in person.constraints.get("AvoidClashes", []):
            category = 'students' if isinstance(person, Student) else 'teachers'
            prev_violations = 0 
            new_violations = 0 
            for p, d in prev_slot_tuples | new_slot_tuples:
                #convert into pure busy count
                base_busy_count = sc.ACTIVE_SCHEDULE[p][d].busymap[category].get(person, 0)
                prev_violations += max(0, base_busy_count - 1)
                delta = 0
                if (p, d) in prev_slot_tuples:
                    delta -= 1
                if (p, d) in new_slot_tuples:
                    delta += 1
                new_busy_count = base_busy_count + delta
                #translate back to constraint measurement
                new_violations += max(0, new_busy_count - 1)
            if new_violations > prev_violations:
                return False, "XHSTT-Constraint"        

        for c in person.constraints.get("ClusterBusyTimes", []):
            if c.required and isinstance(c, ClusterBusyTimes):
                 
                busy_group_count = sum(
                    1 for tg in c.time_groups #checks how many of the time groups are "busy"   
                    if any(slot in simulated_busy for slot in tg)
                )

                busy_group_dev = 0
                if busy_group_count > c.maximum:
                    busy_group_dev = busy_group_count - c.maximum
                elif busy_group_count < c.minimum:
                    busy_group_dev = c.minimum - busy_group_count

                prev_dev = c.raw_pen_map.get(person, 0)

                if busy_group_dev > prev_dev:
                    return False, "XHSTT-Constraint"

        for c in person.constraints.get("LimitIdleTimes", []):
            if c.required and isinstance(c, LimitIdleTimes):
                total_idle_times = 0

                for tg in c.time_groups:
                    busy_indices = [
                        idx for idx, slot in enumerate(tg)
                        if slot in simulated_busy
                    ]

                    #calculates gap between busy indices
                    if len(busy_indices) >= 2:
                        total_idle_times += (
                            busy_indices[-1] - busy_indices[0] + 1
                        ) - len(busy_indices)

                idle_dev = 0
                if total_idle_times > c.maximum:
                    idle_dev = total_idle_times - c.maximum
                elif total_idle_times < c.minimum:
                    idle_dev = c.minimum - total_idle_times

                prev_dev = c.raw_pen_map.get(person, 0)

                if idle_dev > prev_dev:
                    return False, "XHSTT-Constraint"

        for c in person.constraints.get("LimitBusyTimes", []):
            if c.required and isinstance(c, LimitBusyTimes):
                for tg in c.time_groups:
                    #calculate busy times
                    busy_count = len(simulated_busy & set(tg))

                    if busy_count == 0:
                        continue

                    busy_dev = 0
                    if busy_count > c.maximum:
                        busy_dev = busy_count - c.maximum
                    elif busy_count < c.minimum:
                        busy_dev = c.minimum - busy_count

                    prev_dev = c.raw_pen_map.get(person, 0)

                    if busy_dev > prev_dev:
                        return False, "XHSTT-Constraint"

    return True, "ValidSlotTransition"

def generate_candidates(sc, k_max, candidate_category=None, iteration=0, tabu_list_set=set()):
    if candidate_category is None:
        candidate_category = {}
        
    candidates_checked = 0
    swap_candidates_raw = []
    shift_candidates_raw = []
    
    if k_max == 1: 
        k_shift = int(random.random() < 0.5)
    else:
        k_shift = (k_max + 1) // 2
    k_swap = k_max - k_shift    
    
    slots_list = list(sc.swap_slots_set)
    random.shuffle(slots_list)
    
    # 1. Swap Candidates Generation & Logging
    for i in range(len(slots_list)):
        l1, t1, dur1 = slots_list[i]
        for j in range(i + 1, len(slots_list)):
            if len(swap_candidates_raw) == k_max:
                break
            candidates_checked += 1
            l2, t2, dur2 = slots_list[j]
            
            rejection_reason = None
            if dur1 != dur2:
                rejection_reason = "DurationMismatch"
            elif any((period_time, t2[1]) in l1.assigned_slots_info for period_time in range(t2[0], t2[0] + dur2)) or any((period_time, t1[1]) in l2.assigned_slots_info for period_time in range(t1[0], t1[0] + dur1)):
                rejection_reason = "SlotConflict"
            elif l1.people_set.isdisjoint(l2.people_set):
                rejection_reason = "DisjointPeople"
            elif (
                ("swap", l1.name, t1, t2, l2.name) in tabu_list_set
                or ("swap", l2.name, t2, t1, l1.name) in tabu_list_set
            ):
                rejection_reason = "TabuList"
            
            if rejection_reason is not None:
                category_key = f"swap_{rejection_reason}"
                candidate_category[category_key] = candidate_category.get(category_key, 0) + 1
            else:
                slot_obj1 = sc.tuple_to_slot[t1]
                slot_obj2 = sc.tuple_to_slot[t2]
                
                valid1, reason1 = check_slot(
                    slot_obj2, l1, slot_obj1, dur1, sc, swap_lesson=l2
                )
                
                if not valid1:
                    rejection_reason = reason1
                else:
                    valid2, reason2 = check_slot(
                        slot_obj1, l2, slot_obj2, dur2, sc, swap_lesson=l1
                    )
                    
                    if not valid2:
                        rejection_reason = reason2
                
                if rejection_reason is None:
                    candidate_category["swap_accepted"] = candidate_category.get("swap_accepted", 0) + 1
                    swap_candidates_raw.append(("swap", l1, sc.tuple_to_slot[t1], sc.tuple_to_slot[t2], l2))
                else:
                    category_key = f"swap_{rejection_reason}"
                    candidate_category[category_key] = candidate_category.get(category_key, 0) + 1
        if len(swap_candidates_raw) == k_max: 
            break        
    # 2. Shift Candidates Generation & Logging
    for i in range(len(slots_list)):
        l1, t1, dur1 = slots_list[i]              
        all_tuples = list(sc.tuple_to_slot.keys())    
        random.shuffle(all_tuples)
        
        for t2 in all_tuples:
            if len(shift_candidates_raw) >= max(k_shift, k_max - len(swap_candidates_raw)):
                break
            candidates_checked += 1
            p2, d2 = t2
            
            rejection_reason = None
            
            if any(not sc.is_valid_slot(p2 + j, d2) for j in range(dur1)):
                rejection_reason = "InvalidBounds"
            elif any((period_time, t2[1]) in l1.assigned_slots_info for period_time in range(t2[0], t2[0] + dur1)):
                rejection_reason = "SlotConflict"
            elif ("shift", l1.name, t1, t2, None) in tabu_list_set:
                rejection_reason = "TabuList"
            
            if rejection_reason is not None:
                category_key = f"shift_{rejection_reason}"
                candidate_category[category_key] = candidate_category.get(category_key, 0) + 1
            else:
                slot_obj1 = sc.tuple_to_slot[t1]
                slot_obj2 = sc.tuple_to_slot[t2]
                
                valid, reason = check_slot(
                    slot_obj2, l1, slot_obj1, dur1, sc, swap_lesson=None
                )
                
                if valid:
                    candidate_category["shift_accepted"] = candidate_category.get("shift_accepted", 0) + 1
                    shift_candidates_raw.append(("shift", l1, sc.tuple_to_slot[t1], sc.tuple_to_slot[t2], None))  
                    
                    if len(shift_candidates_raw) == max(k_shift, k_max - len(swap_candidates_raw)): 
                        break
                else:
                    category_key = f"shift_{reason}"
                    candidate_category[category_key] = candidate_category.get(category_key, 0) + 1
        if len(shift_candidates_raw) == max(k_shift, k_max - len(swap_candidates_raw)): 
            break         
    if len(shift_candidates_raw) < k_shift:
        if len(swap_candidates_raw) < k_swap:
            transition_list = shift_candidates_raw + swap_candidates_raw 
        else:            
            transition_list = shift_candidates_raw + swap_candidates_raw[:k_max - len(shift_candidates_raw)]
    else:
        if len(swap_candidates_raw) < k_swap:
            transition_list = shift_candidates_raw[:k_max - len(swap_candidates_raw)] + swap_candidates_raw
        else:
            transition_list = shift_candidates_raw[:k_shift] + swap_candidates_raw[:k_swap] 
            
    return transition_list, candidates_checked

def get_results(delta_hard,
                delta_weighted,
                move_acceptance_rule,
                sc):
    if delta_hard < -EPSILON:
        accept = True
        status = "Core Schedule Improvement!"
    elif abs(delta_hard) <= EPSILON:
        if delta_weighted < -EPSILON:
            accept = True
            status = "Soft/Custom Improvement"
        elif abs(delta_weighted) <= EPSILON:
            accept = True
            status = "Accepted Neutral Move"
        else:
            if move_acceptance_rule == "Simulated Annealing":
                prob = math.exp(-delta_weighted / (sc.temp + EPSILON))
                accept = random.random() < prob
                if accept: status = "(Random Weighted) Accepted Soft/Custom Worsening"
                else: status = "(Random Weighted) Rejected Soft/Custom Worsening"
            elif move_acceptance_rule == "Fixed Temperature Metropolis":
                prob = math.exp(-delta_weighted / (sc.start_temp))
                accept = random.random() < prob
                if accept: status = "(Random Weighted) Accepted Soft/Custom Worsening"
                else: status = "(Random Weighted) Rejected Soft/Custom Worsening"
            elif move_acceptance_rule == "First Improvement" or move_acceptance_rule == "Best Improvement":
                accept = False
                status = "Soft/Custom Worsened"
            else:
                accept = False
                status = "Hard Penalty Worsened"
    else:
        accept = False
        status = "Hard Penalty Worsened"
        
    return accept, status

def evaluate_transitions(
    move_acceptance_rule,
    soft_to_custom_ratio,
    transition_data,
    iteration,
    slots_list,
    sc, k_max,
    candidate_category=None,
    curr_weighted=None,
    tabu_list_set=None):
    
    if "Improvement" in move_acceptance_rule:
        transition_list, candidate_count = generate_candidates(sc, k_max,
                                          candidate_category=candidate_category,
                                          iteration=iteration,
                                          tabu_list_set=tabu_list_set)
    else:
        transition_list, candidate_count = generate_candidates(sc, k_max,
                                          candidate_category=candidate_category,
                                          iteration=iteration,
                                          tabu_list_set=set())
    best_transition = tuple()
    best_transition_idx = -1
    min_hard = float('inf')
    min_custom_weighted = float('inf')
    
    if not transition_list:
        return candidate_count, tuple(), -1, float('inf'), float('inf')
    
    baseline_hard, baseline_soft, baseline_custom_timing, baseline_custom_order, baseline_penalties = (
        calculate_schedule_penalty(sc, verbose=False, update_state=False)
    )
    
    for transition in transition_list:
        mode, lesson_a, slot_a, slot_b, lesson_b = transition
        if not isinstance(lesson_a, Lesson) or not (lesson_b is None or isinstance(lesson_b, Lesson)):
            continue
            
        duration = lesson_a.assigned_slots_info[(slot_a.period, slot_a.day)][0]
        prev_slot_a = lesson_a.assigned_slots_info.copy()
        prev_slot_b = lesson_b.assigned_slots_info.copy() if lesson_b else None
        
        apply_transition(sc, mode, lesson_a, slot_a, slot_b, lesson_b, update_slot_set=False)   
        
        #DO NOT UPDATE STATE (simply testing evaluation before confirming it)
        curr_hard, curr_soft, curr_custom_timing, curr_custom_order, candidate_penalties = (
            calculate_schedule_penalty(sc, verbose=False, update_state=False)
        )
        
        hard_delta = curr_hard - baseline_hard
        soft_delta = curr_soft - baseline_soft
        custom_timing_delta = curr_custom_timing - baseline_custom_timing
        custom_order_delta = curr_custom_order - baseline_custom_order
        
        cand_weighted = curr_soft * soft_to_custom_ratio + curr_custom_timing + curr_custom_order
        
        objective_delta = (
            hard_delta
            + soft_delta * soft_to_custom_ratio
            + custom_timing_delta
            + custom_order_delta
        )
        
        objective_delta = round(objective_delta, 2) if curr_weighted is not None else None
        
        transition_idx = len(transition_data)
        is_better = (
            curr_hard < min_hard or
            (abs(curr_hard - min_hard) <= EPSILON and 
            cand_weighted < min_custom_weighted)
        )
        
        if is_better:
            best_transition = mode, lesson_a, slot_a, slot_b, lesson_b
            best_transition_idx = transition_idx
            min_hard = curr_hard
            min_custom_weighted = cand_weighted
            
        affected_constraints = []

        for c in sc.constraint_list:
            previous_penalty = baseline_penalties[c.name]
            candidate_penalty = candidate_penalties[c.name]

            if candidate_penalty != previous_penalty:
                delta = candidate_penalty - previous_penalty
                affected_constraints.append(f"{c.ui_label}->{delta:+.2f}")
                
        transition_data.append({
            "Iteration": iteration,
            "LessonA": lesson_a.name,
            "SlotA": slot_a,
            "LessonB": lesson_b.name if lesson_b else None,
            "SlotB": slot_b,
            "Duration": duration,
            "CheckStatus": True,           
            "HardPenalty": round(curr_hard, 2),
            "WeightedPenalty": round(cand_weighted, 2),
            "HardDelta": round(hard_delta, 2),
            "SoftDelta": round(soft_delta, 2),
            "CustomTimingDelta": round(custom_timing_delta, 2),
            "CustomOrderDelta": round(custom_order_delta, 2),
            "ObjectiveDelta": objective_delta,
            "AffectedConstraints": affected_constraints,
            "BestTransition": is_better,          
            "AcceptStatus": False,           
        })
        
        restore_lesson_assignment(sc, lesson_a, prev_slot_a, lesson_b, prev_slot_b)    
        
    if best_transition_idx != -1:
        transition_data[best_transition_idx]["BestTransition"] = True
                      
    return candidate_count, best_transition, best_transition_idx, min_hard, min_custom_weighted

def run_schedule_optimization(sc, run_options, verbose=True):
    curr_options = copy.deepcopy(Scheduler.BASE_RUN_OPTIONS)
    if run_options:
        for k, v in run_options.items():
            if k in curr_options:
                curr_options[k] = v
            else:
                st.warning(f"Key {k} not in current options.")
                
    with st.expander("View Current Options"):
        st.write(curr_options)
        
    TENURE = 15
    total_candidates = 0
    soft_to_custom_ratio = curr_options['Soft/Custom Weight']
    max_iterations = curr_options['Total Iterations']
    move_acceptance_rule = curr_options['Acceptance Method']
    start_temp = curr_options['Starting Temperature']
    sc.start_temp = start_temp
    cooling_rate = curr_options['Cooling Rate']
    max_candidates = curr_options['Maximum Candidates']
    ui_update_interval = int(min(sc.UI_UPDATE_CYCLE, max_iterations / 100))
    
    sc.temp = start_temp
    lesson_tabu_deque = deque(maxlen=TENURE)
    lesson_tabu_set = set()
    
    st.markdown("### Simulated Annealing Optimization")
    iteration_data = []
    transition_data = []
    candidate_category = {}
    
    curr_hard, curr_soft, curr_custom_timing, curr_custom_order, _ = (
        calculate_schedule_penalty(sc, verbose=False, update_state=True)
    )
    curr_custom_total = curr_custom_timing + curr_custom_order
    curr_weighted = curr_soft * soft_to_custom_ratio + curr_custom_total
    
    best_hard, best_soft, best_custom_timing, best_custom_order, best_custom_total = (
        curr_hard, curr_soft, curr_custom_timing, curr_custom_order, curr_custom_total
    )
    best_custom_weighted = best_soft * soft_to_custom_ratio + best_custom_total
    
    sc.constraint_history = {c.name: [c.latest_penalty] for c in sc.constraint_list}
    
    iteration_data.append({
        "Iteration": 0, 
        "Temperature": sc.temp,
        "Current_Hard": round(curr_hard, 2),
        "Current_Soft": round(curr_soft, 2),
        "Current_Timing": round(curr_custom_timing, 2),
        "Current_Order": round(curr_custom_order, 2),
        "Current_Total": round(curr_custom_total, 2),
        "Best_Hard": round(best_hard, 2),
        "Best_Soft": round(best_soft, 2),
        "Best_Custom_Timing": round(best_custom_timing, 2),
        "Best_Custom_Order": round(best_custom_order, 2),
        "Best_Custom_Total": round(best_custom_total, 2),
        "Time_Elapsed": 0,
        "Status": "Reject"
    })
    
    col1, col2, col3, col4 = st.columns(4)
    p_count = col1.empty()
    p_hard = col2.empty()
    p_soft = col3.empty()
    p_custom = col4.empty()
    
    p_count.metric("Total Candidates Generated", f"{total_candidates}")
    p_hard.metric("Best Hard Penalty", f"{best_hard:.2f}")
    p_soft.metric("Best Soft Penalty", f"{best_soft:.4f}")
    p_custom.metric("Best Custom Penalty", f"{best_custom_total:.4f}")
    
    progress_bar = st.progress(0.0, text="Initializing optimization engine...")
    st.divider()
    slots_list = list(sc.swap_slots_set)
   
    
    start_time = time.time()
    core_algo_time = 0.0
    p_algo_time = st.empty()
    
    for iteration in range(1, max_iterations + 1):
        total_iter_count = iteration
        
        algo_start = time.time()
        candidate_count, transition, transition_idx, cand_hard, cand_weighted = evaluate_transitions(
            move_acceptance_rule, 
            soft_to_custom_ratio,
            transition_data,
            total_iter_count,
            slots_list,
            sc, max_candidates,
            candidate_category=candidate_category,
            curr_weighted=curr_weighted,
            tabu_list_set=lesson_tabu_set
        )
        total_candidates += candidate_count
        if not isinstance(transition, tuple) or len(transition) != 5:
            accept = False
            status = "no transition found"
            mode, lesson_a, slot_a, slot_b, lesson_b = None, None, None, None, None
            delta_hard = 0
            delta_weighted = 0
        else:
            mode, lesson_a, slot_a, slot_b, lesson_b = transition
            delta_hard = cand_hard - curr_hard
            delta_weighted = cand_weighted - curr_weighted                                             
            
            accept, status = get_results(
                                delta_hard, 
                                delta_weighted, 
                                move_acceptance_rule, 
                                sc,
            )
        
            if accept:
                if not isinstance(slot_a, TimeSlot) or not isinstance(slot_b, TimeSlot):
                    st.error(
                        f"Accepted move blocked by TimeSlot guard: "
                        f"slot_a type={type(slot_a)}, slot_b type={type(slot_b)}"
                    )
                apply_transition(sc, mode, lesson_a, slot_a, slot_b, lesson_b, True)
                slots_list = list(sc.swap_slots_set)
                
                curr_hard, curr_soft, curr_custom_timing, curr_custom_order, _ = calculate_schedule_penalty(
                    sc, verbose=False, update_state=True 
                )
                curr_custom_total = curr_custom_timing + curr_custom_order
                curr_weighted = curr_soft * soft_to_custom_ratio + curr_custom_total
                
                for c in sc.constraint_list:
                    sc.constraint_history[c.name].append(c.latest_penalty)
                    
                transition_data[transition_idx]["AcceptStatus"] = True
                
                if mode == "shift":
                    inverse_move = (mode, lesson_a.name, (slot_b.period, slot_b.day), (slot_a.period, slot_a.day), None)
                elif mode == "swap":
                    inverse_move = (mode, lesson_a.name, (slot_b.period, slot_b.day), (slot_a.period, slot_a.day), lesson_b.name)
                    
                if inverse_move not in lesson_tabu_set:
                    if len(lesson_tabu_deque) == TENURE:
                        removed = lesson_tabu_deque.popleft()
                        lesson_tabu_set.remove(removed)
                    lesson_tabu_deque.append(inverse_move)
                    lesson_tabu_set.add(inverse_move)
                    
                is_new_best = (
                    curr_hard < best_hard or
                    (abs(curr_hard - best_hard) <= EPSILON and 
                    curr_weighted < best_custom_weighted)
                )
                
                if is_new_best:
                    drop_hard = best_hard - curr_hard
                    drop_soft = best_soft - curr_soft
                    drop_custom = best_custom_total - curr_custom_total
                    
                    sc.save_best_snapshot()
                    best_hard = curr_hard
                    best_soft = curr_soft
                    best_custom_timing = curr_custom_timing
                    best_custom_order = curr_custom_order
                    best_custom_total = curr_custom_total
                    toast_msg = []
                    if drop_hard > EPSILON:
                        toast_msg.append(f"Hard: -{drop_hard:.2f}")
                    if drop_soft > EPSILON:
                        toast_msg.append(f"Soft: -{drop_soft:.4f}")
                    if drop_custom > EPSILON:
                        toast_msg.append(f"Custom: -{drop_custom:.4f}")
                        
                    if toast_msg:
                        st.toast(f"New Record! ({', '.join(toast_msg)})", icon="🔥")
                    status = "Accept + Global Improvement"   
                    
        algo_end = time.time()
        core_algo_time += (algo_end - algo_start)
        
        elapsed = time.time() - start_time
        iteration_data.append({
            "Iteration": total_iter_count,
            "Temperature": round(sc.temp, 2),
            "Current_Hard": round(curr_hard, 2),
            "Current_Soft": round(curr_soft, 2),
            "Current_Timing": round(curr_custom_timing, 2),
            "Current_Order": round(curr_custom_order, 2),
            "Current_Total": round(curr_custom_total, 2),
            "Best_Hard": round(best_hard, 2),
            "Best_Soft": round(best_soft, 2),
            "Best_Custom_Timing": round(best_custom_timing, 2),
            "Best_Custom_Order": round(best_custom_order, 2),
            "Best_Custom_Total": round(best_custom_total, 2),
            "Time_Elapsed": round(elapsed, 2),
            "Status": status         
        })
        
        sc.temp *= cooling_rate
        
        elapsed_iter = time.time() - start_time
        avg_iter_time = elapsed_iter / iteration
        remaining = (max_iterations - iteration) * avg_iter_time
        next_update = (ui_update_interval - iteration % ui_update_interval) * avg_iter_time
        
        if (
            iteration % ui_update_interval == 0
            or iteration == 1
            or iteration == max_iterations
        ):
            p_algo_time.write(f"Total Elapsed: {core_algo_time:.2f}/{elapsed:.2f}s")
            
            # Display simple dictionary category sorted by frequency
            p_count.metric("Total Candidates Generated", f"{total_candidates}")
            
            p_hard.metric(
                "Best Hard Penalty",
                f"{best_hard:.2f}",
                delta=f"{curr_hard - best_hard:.2f}" if curr_hard != best_hard else None,
            )
            p_soft.metric("Best Soft Penalty", f"{best_soft:.4f}")
            p_custom.metric(
                "Best Custom Penalty",
                f"{best_custom_total:.4f}",
                delta=f"{curr_custom_total - best_custom_total:.4f}" if curr_custom_total != best_custom_total else None,
                delta_color="inverse",
            )
            
            progress_val = (iteration) / max_iterations
            progress_bar.progress(
                progress_val,
                text=f"Optimizing... {elapsed/60:.2f}m elapsed, {remaining/60:.2f}m remaining. Iteration {iteration} complete, average time {avg_iter_time:.2f}s. Updates in ~{next_update:.2f}s.",
            )
            
    st.success(
        f"Optimization Complete! Final Penalty: Custom={best_custom_total:.4f} |"
        f" Hard={best_hard:.4f} | Soft={best_soft:.7f}"
    )
    
    iteration_df = pd.DataFrame(iteration_data)
    transition_df = pd.DataFrame(transition_data)
    st.write(transition_df.head())
    st.write(iteration_df.head())
    st.write(candidate_category)    
    return core_algo_time, sc.get_master_clash_report(), iteration_df, transition_df, candidate_category