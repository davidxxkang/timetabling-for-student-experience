from __future__ import annotations
import streamlit as st
import pandas as pd
from typing import Iterable, Set, Tuple, List, Optional
from app_objects import Person, Lesson, Student, Teacher, PersonGroup, EventGroup, TimeGroup
from app_scheduler import Scheduler

# ==========================================
# BASE CONSTRAINT CLASS
# ==========================================
class Constraint:
    def __init__(
        self, 
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
    ) -> None:
        """Base hard/soft constraint for XHSTT specification."""
        self.type = self.__class__.__name__
        self.name = name
        self.required = required
        self.weight = weight
        self.cost_function = cost_function
        self.times: set[Tuple[int, int]] = set()
        self.is_validated: bool = False
        self.latest_penalty: int = 0
        self.ui_label = f"[{"H" if self.required else "S"}{self.name}]"
        self.lessons: list[Lesson] = []
        self.teachers: list[Teacher] = []
        self.students: list[Student] = []
        self.resources: list[Person] = []
        self.event_groups: list[EventGroup] = []
        self.person_groups: list[PersonGroup] = []

    def parse_time_groups(
        self, 
        times: Iterable[Tuple[int, int]] | None = None, 
        time_groups: Iterable[TimeGroup] | None = None
    ) -> set[Tuple[int, int]]:
        """Flattens times and time groups directly into standard (period, day) tuples."""
        parsed_times: set[Tuple[int, int]] = set()
        if times:
            for t in times:
                parsed_times.add(t)
        if time_groups:
            for group in time_groups:
                for t in group.times:
                    parsed_times.add((t.period, t.day))
        return parsed_times

    @property
    def lesson(self) -> Lesson | None:
        return self.lessons[0] if len(self.lessons) == 1 else None

    def summary(self, icon: str, sc: Scheduler) -> str:
        lesson_name = self.lesson.name if self.lesson else "Multiple/No Lessons"
        details = f"{icon} {lesson_name}"
        if self.times:
            details += f" at {' '.join(str(slot) for slot in sorted(self.times))}"
        return details
    
    def apply_to_schedule(self) -> None:
        for l in self.lessons:
            l.add_constraint(self)
        for person in self.resources:
            person.add_constraint(self)
        for g in self.event_groups:
            g.add_constraint(self)
                
    def validate(self, sc: Scheduler) -> tuple[bool, str]:
        """Blank validation stub intended to be overridden by subclasses."""
        return True, ""
    
    def get_penalty(self, deviation: int) -> int:
        if deviation <= 0:
            return 0
        if self.cost_function == "Linear":
            penalty = deviation
        elif self.cost_function == "Quadratic":
            penalty = deviation ** 2
        elif self.cost_function == "Step":
            penalty = 1
        else:
            penalty = deviation
        return penalty * self.weight

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        if update_state:
            self.latest_penalty = 0
        return 0
    
    def calc_range_deviation(
        self, 
        val: int, 
        min_val: int, 
        max_val: int, 
        info: Optional[str] = None, 
        allow_zero_min: bool = False
    ) -> int:
        cls_name = self.__class__.__name__

        if val > max_val:
            diff = val - max_val
            if info is not None:
                print(f"  [!] [{cls_name}] {info}: Count ({val}) > Max ({max_val})")
            return diff
        elif val < min_val:
            if allow_zero_min and val == 0:
                if info is not None:
                    print(f"  [✓] [{cls_name}] {info}: Count (0) valid (inactive)")
                return 0
            diff = min_val - val
            if info is not None:
                print(f"  [!] [{cls_name}] {info}: Count ({val}) < Min ({min_val})")
            return diff
        else:
            if info is not None:
                print(f"  [✓] [{cls_name}] {info}: Count ({val}) valid [{min_val}-{max_val}]")
            return 0

Constraints = Constraint

# ==========================================
# INTERMEDIATE CATEGORY CLASSES
# ==========================================

class EventConstraint(Constraint):
    def __init__(
        self,
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(name, required, weight, cost_function)
        lessons: list[Lesson] = list(linked_events) if linked_events is not None else []
        self.event_groups = list(linked_event_groups) if linked_event_groups is not None else []
        if linked_event_groups:
            for eg in linked_event_groups:
                for l in eg.lessons:
                    if l not in lessons:
                        lessons.append(l)
        self.lessons = lessons
        self.raw_pen_map: dict[Lesson | EventGroup, int] = {}

class TimedEvent(EventConstraint):
    def __init__(
        self,
        name: str,
        times: Iterable[Tuple[int, int]] | None = None,
        time_groups: Iterable[TimeGroup] | None = None,
        required: bool = False,
        weight: int = 1,
        cost_function: str = "Linear",
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_events=linked_events, 
            linked_event_groups=linked_event_groups
        )
        self.times = self.parse_time_groups(times, time_groups)

    def validate(self, sc: Scheduler) -> tuple[bool, str]:
        """Validates time slots for timed event constraints."""
        try:
            for period, day in self.times:
                if not sc.is_valid_slot(period, day):
                    return False, f"Invalid slot ({period}, {day})"
        except Exception as e:
            st.write(self.__class__.__name__)
            st.write(self.times)
            raise Exception(e)
        self.is_validated = True
        return True, ""

class ResourceConstraint(Constraint):
    def __init__(
        self,
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(name, required, weight, cost_function)
        teachers: list[Teacher] = list(linked_teachers) if linked_teachers is not None else []
        students: list[Student] = list(linked_students) if linked_students is not None else []
        self.person_groups: list[PersonGroup] = list(linked_person_groups) if linked_person_groups is not None else []

        if linked_person_groups:
            for pg in linked_person_groups:
                for t in pg.teachers:
                    teachers.append(t)
                for s in pg.students:
                    students.append(s)
        self.teachers = teachers
        self.students = students
        self.resources: list[Person] = self.teachers + self.students
        self.raw_pen_map: dict[Person | PersonGroup, int] = {}

class TimedResource(ResourceConstraint):
    def __init__(
        self,
        name: str,
        times: Iterable[Tuple[int, int]] | None = None,
        time_groups: Iterable[TimeGroup] | None = None,
        required: bool = False,
        weight: int = 1,
        cost_function: str = "Linear",
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_teachers=linked_teachers, 
            linked_students=linked_students,
            linked_person_groups=linked_person_groups
        )
        self.times = self.parse_time_groups(times, time_groups)

    def validate(self, sc: Scheduler) -> tuple[bool, str]:
        """Validates time slots for timed resource constraints."""
        for period, day in self.times:
            if not sc.is_valid_slot(period, day):
                return False, f"Invalid slot ({period}, {day})"
        self.is_validated = True
        return True, ""

Event = EventConstraint
Resource = ResourceConstraint

# ==========================================
# SPECIFIC EVENT CONSTRAINTS
# ==========================================

class AssignTime(EventConstraint):
    def __init__(
        self,
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(name, required, weight, cost_function, linked_events, linked_event_groups)

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.lessons)} lesson(s)")
        
        for l in self.lessons:
            assigned = len(l.assigned_slots_set)
            unassigned = max(0, l.duration - assigned)
            if unassigned > 0 and verbose:
                print(f"  [!] '{l.name}': Short by {unassigned} slot(s) ({assigned}/{l.duration})")
            elif verbose:
                print(f"  [✓] '{l.name}': Fully assigned ({assigned}/{l.duration})")
            
            if update_state:
                self.raw_pen_map[l] = unassigned
            total_penalty += self.get_penalty(unassigned)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Penalty = {total_penalty}")
        return total_penalty

class PreferTimes(TimedEvent):
    def __init__(
        self,
        name: str,
        times: Iterable[Tuple[int, int]] | None = None,
        required: bool = False,
        weight: int = 1,
        cost_function: str = "Linear",
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
        time_groups: Iterable[TimeGroup] | None = None,
        duration: int | None = None,
    ) -> None:
        super().__init__(
            name, times=times, required=required, weight=weight, cost_function=cost_function, 
            linked_events=linked_events, linked_event_groups=linked_event_groups, 
            time_groups=time_groups
        )
        self.check_only_duration = duration

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.lessons)} lesson(s), targets: {sorted(list(self.times))}")
        
        total_penalty = 0
        total_deviation = 0
        for l in self.lessons:
            deviation = 0
            if not l.assigned_slots_info:
                if verbose:
                    print(f"  [-] '{l.name}': No slots assigned")
                continue

            for slot_tuple, info in l.assigned_slots_info.items():
                slot_dur = info[0]
                if not self.check_only_duration or slot_dur == self.check_only_duration:
                    if slot_tuple not in self.times:
                        if verbose:
                            print(f"  [!] '{l.name}': Slot {slot_tuple} not preferred (dur {slot_dur})")
                        deviation += slot_dur
                    elif verbose:
                        print(f"  [✓] '{l.name}': Preferred slot {slot_tuple}")
        
            if update_state:
                self.raw_pen_map[l] = deviation
            total_deviation += deviation
            total_penalty += self.get_penalty(deviation)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty


class SplitEvents(EventConstraint):
    def __init__(
        self, 
        name: str,
        required: bool, 
        weight: int,
        cost_function: str,
        minimum_duration: int,
        maximum_duration: int,
        minimum_amount: int,
        maximum_amount: int,
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_events=linked_events, 
            linked_event_groups=linked_event_groups
        )
        self.minimum_duration = minimum_duration
        self.maximum_duration = maximum_duration
        self.minimum_amount = minimum_amount
        self.maximum_amount = maximum_amount
        self.raw_pen_map: dict[Lesson, tuple[int, int]] = {}
        
    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.lessons)} lesson(s)")

        for l in self.lessons:
            sub_events = list(l.assigned_slots_info.values())
            current_amount = len(sub_events)
            
            diff_duration = 0
            for info in sub_events:
                duration = info[0]
                diff_duration += self.calc_range_deviation(
                    duration, self.minimum_duration, self.maximum_duration, 
                    info=f"'{l.name}' Block Dur" if verbose else None
                )
                
            diff_amount = self.calc_range_deviation(
                current_amount, self.minimum_amount, self.maximum_amount, 
                info=f"'{l.name}' Split Count" if verbose else None
            )
        
            lesson_dev = diff_duration + diff_amount
            total_deviation += lesson_dev
            if update_state:
                self.raw_pen_map[l] = (diff_duration, diff_amount)
            total_penalty += self.get_penalty(lesson_dev)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty

class DistributeSplitEvents(EventConstraint):
    def __init__(
        self, 
        name: str,
        required: bool, 
        weight: int,
        cost_function: str,
        minimum: int,
        maximum: int,
        duration: int,
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_events=linked_events, 
            linked_event_groups=linked_event_groups
        )
        self.duration = duration
        self.minimum = minimum
        self.maximum = maximum
        self.raw_pen_map: dict[Lesson, int] = {}
    
    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.lessons)} lesson(s)")

        for l in self.lessons:
            duration_count = sum(1 for info in l.assigned_slots_info.values() if info[0] == self.duration)
            diff = self.calc_range_deviation(
                duration_count, self.minimum, self.maximum, 
                info=f"'{l.name}' (dur {self.duration})" if verbose else None
            )

            total_deviation += diff
            if update_state:
                self.raw_pen_map[l] = diff
            total_penalty += self.get_penalty(diff)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty


class LinkEvents(EventConstraint):
    def __init__(
        self,
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        linked_events: list[Lesson] | None = None,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_events=linked_events, 
            linked_event_groups=linked_event_groups
        )

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.lessons)} lesson(s)")

        event_time_sets = []
        for l in self.lessons:
            event_time_sets.append(l.assigned_slots_set)
            if verbose:
                print(f"  Lesson '{l.name}' occupies {len(l.assigned_slots_set)} slots.")

        if len(event_time_sets) >= 2:
            all_times = set.union(*event_time_sets)
            shared_times = set.intersection(*event_time_sets)
            unshared_count = len(all_times) - len(shared_times)
            if unshared_count > 0:
                unshared_slots = all_times - shared_times
                if verbose:
                    print(f"  [!] Misaligned slots across linked lessons: {sorted(list(unshared_slots))}")
            else:
                if verbose:
                    print(f"  [✓] All {len(self.lessons)} linked lessons are synchronized.")
            
            total_deviation += unshared_count
            if update_state:
                for l in self.lessons:
                    self.raw_pen_map[l] = unshared_count
            total_penalty += self.get_penalty(unshared_count)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty

class SpreadEvents(EventConstraint):
    def __init__(
        self, 
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        time_groups_list: Iterable[TimeGroup] | None = None,
        minimum: int = 0,
        maximum: int = 0,
        linked_event_groups: list[EventGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_event_groups=linked_event_groups
        )
        self.event_groups = linked_event_groups or []
        self.time_groups: list[tuple[set[Tuple[int, int]], TimeGroup]] = []
        
        if time_groups_list:
            for group in time_groups_list:
                group_tuples = group.time_tuple_set
                self.time_groups.append((group_tuples, group))
        
        self.minimum = minimum
        self.maximum = maximum
        self.raw_pen_map: dict[EventGroup, int] = {}

    def get_deviation(self, sc, verbose: bool = True, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.event_groups)} group(s)")
        
        for eg in self.event_groups:
            eg_total_diff = 0
            for time_set, tg in self.time_groups:
                assigned = 0
                for lesson in eg.lessons:
                    for slot in lesson.assigned_slots_info:
                        if slot in time_set:
                            assigned += 1
                            break
                        
                diff = self.calc_range_deviation(
                    assigned, self.minimum, self.maximum, 
                    info=f"Group '{eg.name}'" if verbose else None
                )
                eg_total_diff += diff
                total_deviation += diff
                total_penalty += self.get_penalty(diff)

            if update_state:
                self.raw_pen_map[eg] = eg_total_diff
            
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty

# ==========================================
# SPECIFIC RESOURCE CONSTRAINTS
# ==========================================

class AvoidClashes(ResourceConstraint):
    def __init__(
        self,
        name: str,
        required: bool,
        weight: int,
        cost_function: str,
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function,
            linked_teachers=linked_teachers,
            linked_students=linked_students,
            linked_person_groups=linked_person_groups
        )

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.resources)} resource(s)")

        for person in self.resources:
            person_clashes = 0
            category = 'students' if isinstance(person, Student) else 'teachers'
            for period, day in person.busy_times_set:
                count = sc.ACTIVE_SCHEDULE[period][day].busymap[category].get(person, 0)
                if count > 1:
                    clash_count = count - 1
                    person_clashes += clash_count
                    if verbose:
                        lesson_names = [l.name for l in person.schedule[period][day].lessons]
                        print(f"  [!] Clash for '{person.name}' at ({period}, {day}): {count} lessons {lesson_names}")

            if person_clashes == 0 and verbose:
                print(f"  [✓] '{person.name}': No clashes")

            total_deviation += person_clashes
            if update_state:
                self.raw_pen_map[person] = person_clashes
            total_penalty += self.get_penalty(person_clashes)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty
                    
class AvoidUnavailableTimes(TimedResource):    
    def __init__(
        self,
        name: str,
        times: Iterable[Tuple[int, int]] | None = None,
        time_groups: Iterable[TimeGroup] | None = None,
        required: bool = False,
        weight: int = 1,
        cost_function: str = "Linear",
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, times=times, time_groups=time_groups, required=required, weight=weight, 
            cost_function=cost_function, linked_teachers=linked_teachers, 
            linked_students=linked_students, linked_person_groups=linked_person_groups
        )
        self.raw_pen_map: dict[Person, int] = {}

    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.resources)} resource(s)")

        for person in self.resources:
            violations = person.busy_times_set.intersection(self.times)
            person_violations = len(violations)

            if verbose:
                for period, day in violations:
                    lesson_names = [l.name for l in person.schedule[period][day].lessons]
                    print(f"  [!] '{person.name}': Blocked slot ({period}, {day}) for lessons {lesson_names}")

            if person_violations == 0 and verbose:
                print(f"  [✓] '{person.name}': Fully clear")

            total_deviation += person_violations
            if update_state:
                self.raw_pen_map[person] = person_violations
            total_penalty += self.get_penalty(person_violations)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty


class ClusterBusyTimes(ResourceConstraint):
    def __init__(
        self, 
        name: str,
        required: bool, 
        weight: int,
        cost_function: str,
        time_groups_list: Iterable[TimeGroup] | None = None,
        minimum: int = 0,
        maximum: int = 0,
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_teachers=linked_teachers, 
            linked_students=linked_students,
            linked_person_groups=linked_person_groups
        )
        self.time_groups: list[set[Tuple[int, int]]] = []
        if time_groups_list:
            for group in time_groups_list:
                group_tuples = set()
                for t in group.times:
                    group_tuples.add((t.period, t.day))
                self.time_groups.append(group_tuples)
        self.minimum = minimum
        self.maximum = maximum
        
    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.resources)} resource(s)")

        for person in self.resources:
            busy_count = 0
            for group_times in self.time_groups:
                if not group_times.isdisjoint(person.busy_times_set):
                    busy_count += 1
            
            diff = self.calc_range_deviation(
                busy_count, self.minimum, self.maximum, 
                info=f"'{person.name}'" if verbose else None
            )

            total_deviation += diff
            if update_state:
                self.raw_pen_map[person] = diff
            total_penalty += self.get_penalty(diff)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty

            
class LimitIdleTimes(ResourceConstraint):
    def __init__(
        self, 
        name: str,
        required: bool, 
        weight: int,
        cost_function: str,
        time_groups_list: Iterable[TimeGroup] | None = None,
        minimum: int = 0,
        maximum: int = 0,
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_teachers=linked_teachers, 
            linked_students=linked_students,
            linked_person_groups=linked_person_groups
        )
        
        self.time_groups: list[list[Tuple[int, int]]] = []
        if time_groups_list:
            for group in time_groups_list:
                group_tuples = []
                for t in group.times:
                    group_tuples.append((t.period, t.day))
                sorted_tuples = sorted(group_tuples, key=lambda item: (item[0], item[1]))
                self.time_groups.append(sorted_tuples)
        self.minimum = minimum
        self.maximum = maximum
    
    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.resources)} resource(s)")

        for person in self.resources:
            resource_total_idle = 0
            for time_group in self.time_groups:
                #find the busy times on that day.
                busy_periods = [t[0] for t in time_group if t in person.busy_times_set]
                if busy_periods:
                    #get the first and last index they are busy, then subtract by amount.
                    group_idle = (busy_periods[-1] - busy_periods[0] + 1) - len(busy_periods)
                    resource_total_idle += group_idle

            diff = self.calc_range_deviation(
                resource_total_idle, self.minimum, self.maximum, 
                info=f"'{person.name}'" if verbose else None
            )
            
            total_deviation += diff
            if update_state:
                self.raw_pen_map[person] = diff
            total_penalty += self.get_penalty(diff)
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty


class LimitBusyTimes(ResourceConstraint):
    def __init__(
        self, 
        name: str,
        required: bool, 
        weight: int,
        cost_function: str,
        time_groups_list: Iterable[TimeGroup] | None = None,
        minimum: int = 0,
        maximum: int = 0,
        linked_teachers: list[Teacher] | None = None,
        linked_students: list[Student] | None = None,
        linked_person_groups: list[PersonGroup] | None = None,
    ) -> None:
        super().__init__(
            name, required, weight, cost_function, 
            linked_teachers=linked_teachers, 
            linked_students=linked_students,
            linked_person_groups=linked_person_groups
        )
        self.time_groups: list[set[Tuple[int, int]]] = []
        if time_groups_list:
            for group in time_groups_list:
                group_tuples = set()
                for t in group.times:
                    group_tuples.add((t.period, t.day))
                self.time_groups.append(group_tuples)
        self.minimum = minimum
        self.maximum = maximum
    
    def get_deviation(self, sc, verbose: bool = False, update_state: bool = True) -> int:
        total_penalty = 0
        total_deviation = 0
        if verbose:
            print(f"[{self.__class__.__name__}: '{self.name}'] Evaluating {len(self.resources)} resource(s)")

        for person in self.resources:
            person_total_diff = 0
            for group in self.time_groups:
                busy_in_group = person.busy_times_set.intersection(group)
                current_busy = len(busy_in_group)
                
                extra_str = ""
                if verbose and current_busy > 0:
                    busy_lessons = [l.name for slot_period, slot_day in busy_in_group for l in person.schedule[slot_period][slot_day].lessons]
                    extra_str = f" | Lessons: {busy_lessons}"

                diff = self.calc_range_deviation(
                    current_busy, self.minimum, self.maximum, 
                    info=f"'{person.name}' Group{extra_str}" if verbose else None, 
                    allow_zero_min=True
                )
                person_total_diff += diff
                total_deviation += diff
                total_penalty += self.get_penalty(diff)

            if update_state:
                self.raw_pen_map[person] = person_total_diff
        
        if update_state:
            self.latest_penalty = total_penalty
        if verbose:
            print(f"  --> Total Deviation = {total_deviation} | Penalty = {total_penalty}")
        return total_penalty

# ==========================================
# APPLICATION LOGIC
# ==========================================
def apply_constraints(constraint_list: list[Constraint], lesson_list: list[Lesson], lesson_map: dict):
    for c in constraint_list:
        c.apply_to_schedule()
        target_name = c.lesson.name if c.lesson else "Multiple/Global Targets"
        print(f"✅ Applied {c.type} to {target_name} (Cost: {c.cost_function}, Weight: {c.weight})")
    
    return lesson_list, lesson_map