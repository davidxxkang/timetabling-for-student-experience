from __future__ import annotations
import collections
import streamlit as st
from typing import Iterable, Sequence, Collection, TYPE_CHECKING, ClassVar
if TYPE_CHECKING:
    from app_constraints import Constraints

# Strict type aliases for standardized schedule data
SlotVal = tuple[int, float]  # (duration, custom penalty)
SlotKey = tuple[int, int]    # (period, day)

class TimeGroup:
    def __init__(self, name) -> None:
        self.name = name
        self.times: set[TimeSlot] = set()
        self.time_id_list = []
        self.time_tuple_set = set()
        
    def add_times(self, times: list[TimeSlot]) -> None:
        self.times.update(times)
        self.time_id_list.extend([t.id for t in times])
        self.time_tuple_set.update([(t.period, t.day) for t in self.times])
            
class EventGroup:
    def __init__(self, name) -> None:
        self.name = name
        self.lessons = []
        self.lessons_set = set()
        self.constraints = []
    
    def add_events(self, events: list):
        self.lessons.extend(events)
        self.lessons_set.update(events)
        
    def add_constraint(self, constraint: Constraints):
        self.constraints.append(constraint)

class PersonGroup: 
    def __init__(self, name) -> None:
        self.name = name
        self.students = []
        self.teachers = []
        self.people_set = set()
        
    def add_students(self, students: list[Student]):
        self.students.extend(students)
        self.people_set.update(students)
    
    def add_teachers(self, teachers: list[Teacher]):    
        self.teachers.extend(teachers)
        self.people_set.update(teachers)
        
    
class TimeSlot:
    def __init__(self, sc, time_id: str, time_groups: Iterable[TimeGroup]) -> None:
        self.id = time_id
        last_underscore = time_id.rfind("_")
        day = time_id[:last_underscore]
        period = time_id[last_underscore + 1:]
        self.period = int(period) - 1
        self.day = sc.day_to_idx[day]
        self.ui_label = f"{day} Period {period}"
        self.groups: set[TimeGroup] = set(time_groups) if time_groups else set()

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, TimeSlot):
            return self.id == other.id
        return False

    def __repr__(self) -> str:
        return f"TimeSlot(id={self.id}, p={self.period}, d={self.day})"
    
class Person:
    def __init__(self, num_periods, num_days, name: str, groups: list[PersonGroup]) -> None:
        from app_scheduler import Scheduler        
        self.name = name
        self.groups: set[PersonGroup] = set(groups) if groups else set()    
        self.constraints: dict[str, list[Constraints]] = {}
        self.lesson_list = []
        self.schedule: list[list[ScheduleCell]] = [
            [ScheduleCell() for _ in range(num_days)] 
            for _ in range(num_periods)
        ]
        self.busy_times_set = set()
    
    def add_to_lesson_list(self, lesson_list: Iterable[Lesson]):
        self.lesson_list.extend(lesson_list)
                
    def add_constraint(self, c: Constraints):
        c_type = type(c).__name__
        if c_type not in self.constraints:
            self.constraints[c_type] = []
        self.constraints[c_type].append(c)
    
    def assign_lesson_to_character(self, lesson_obj: Lesson, slot_info: dict[SlotKey, SlotVal]) -> None:
        """Assigns the Lesson object to specific slots on the character's personal schedule."""
        for (period, day), (duration, _) in slot_info.items():
            for i in range(duration):
                try:
                    self.schedule[period + i][day].add_lesson(lesson_obj)
                except IndexError:
                    if not self.schedule:
                        raise IndexError(f"Student Schedule is empty. Cannot access period {period + i}, day {day}.")
                    raise IndexError(f"Accessed period {period + i}, day {day}.")

                self.busy_times_set.add((period + i, day))

    def remove_lesson_from_character(self, lesson_obj: Lesson) -> None:
        """Removes the Lesson object from the character's personal schedule."""
        for (period, day), (duration, _) in lesson_obj.assigned_slots_info.items():
            for i in range(duration):
                try:
                    self.schedule[period + i][day].remove_lesson(lesson_obj)
                except IndexError:
                    raise IndexError(f"Accessed period {period + i}, day {day}")
                if not self.schedule[period + i][day].lessons:
                    self.busy_times_set.discard((period + i, day))

    def reset(self) -> None:
        if hasattr(self, 'conflicts'):
            self.conflicts = {}
        self.busy_times_set = set()
        for row in self.schedule:
            for cell in row:
                cell.clear()
        
    def display_schedule_as_str(self) -> list[list[str | None]]:
        return [
            [("/".join(sorted([l.name for l in cell.lessons])) if cell.lessons else None) for cell in row]
            for row in self.schedule
        ]  


class Student(Person):
    def __init__(self, num_periods: int, num_days: int, name: str, groups: list[PersonGroup]) -> None:
        super().__init__(num_periods, num_days, name, groups)
        self.lunch_period = None
    
    def get_credits(self) -> int:
        return sum(lesson.credits for lesson in self.lesson_list)


class Teacher(Person):
    def __init__(self, num_periods: int, num_days: int, name: str, groups: list[PersonGroup]) -> None:
        super().__init__(num_periods, num_days, name, groups)

class Lesson:
    def __init__(
        self, 
        name: str, 
        duration: int, 
        credits: int, 
        movable: bool,
        teachers: Collection[Teacher], 
        students: Collection[Student],
        res_vector: list[int],
        cognitive_effort: int = 0,
        groups: set[EventGroup] | None = None,
    ) -> None:
        self._name = name
        self.duration = duration 
        self.credits = credits
        self.movable = movable
        self.teachers = set(teachers) if teachers else set()
        self.students = set(students) if students else set() 
        self.people = list(teachers) + list(students)
        self.people_set = set(self.people)
        self.groups = set(groups) if groups else set()
        self.cognitive_effort = cognitive_effort
        self.res_vector = res_vector
        self.assigned_slots_info: dict[SlotKey, SlotVal] = {}
        self.slot_to_start: dict[SlotKey, SlotKey] = {}
        self.assigned_slots_set: set[SlotKey] = set()
        self.total_custom_penalty = 0
        self.conflicts: dict[SlotKey, set[Student]] = {}
        self.constraints: dict[str, list[Constraints]] = {}
        
    @property
    def name(self) -> str:
        return self._name 
        
    def __hash__(self):
        return hash(self._name)

    def __eq__(self, other):
        if isinstance(other, Lesson):
            return self._name == other._name
        return False
    
    def __repr__(self) -> str:
        return f"Lesson({self._name!r})"
    
    def add_constraint(self, c: Constraints):
        c_type = type(c).__name__
        if c_type not in self.constraints:
            self.constraints[c_type] = []
        self.constraints[c_type].append(c)
    
    def reset(self) -> None:
        self.assigned_slots_info = {}
        self.slot_to_start = {}
        self.assigned_slots_set = set()
        self.total_custom_penalty = 0
        self.conflicts = {}
    
class ScheduleCell:
    def __init__(self) -> None:
        self.lessons: set[Lesson] = set()

    def add_lesson(self, lesson: Lesson) -> bool:
        if lesson not in self.lessons:
            self.lessons.add(lesson)
            return True
        return False

    def remove_lesson(self, lesson: Lesson) -> bool:
        if lesson in self.lessons:
            self.lessons.remove(lesson)
            return True
        return False

    @property
    def has_clash(self) -> bool:
        return len(self.lessons) > 1

    def clear(self):
        self.lessons.clear()
    
    def get_display_text(self) -> str:
        return "\n".join([l.name for l in self.lessons]) if self.lessons else ""


class GlobalScheduleCell(ScheduleCell):
    def __init__(self, time_slot: TimeSlot | None = None) -> None:
        super().__init__()
        self.conflicts: dict[SlotKey, set[Lesson]] = {}
        self.busymap: dict[str, collections.Counter] = {
            'students': collections.Counter(),
            'teachers': collections.Counter()
        }
        self.time_slot = time_slot

    def clear(self):
        super().clear()
        self.busymap['students'].clear()
        self.busymap['teachers'].clear()

    def add_lesson(self, lesson: Lesson) -> bool:
        added = super().add_lesson(lesson)
        if added:
            if lesson.students:
                self.busymap['students'].update(lesson.students)
            if lesson.teachers:
                self.busymap['teachers'].update(lesson.teachers)
            return True
        failed_msg = f"failed to assign {lesson.name} to ACTIVESCHEDULECELL. current lessons: " + str(self.lessons)
        st.error(failed_msg)
        raise ValueError(failed_msg)
        return False

    def add_teachers(self, teachers: list[Teacher]):
        for t in teachers:
            self.busymap['teachers'][t] += 1
    
    def add_students(self, students: list[Student]):
        for s in students:
            self.busymap['students'][s] += 1    

    def remove_lesson(self, lesson: Lesson) -> bool:
        removed = super().remove_lesson(lesson)
        if removed:
            if lesson.students:
                self.remove_students(lesson.students)
            if lesson.teachers:
                self.remove_teachers(lesson.teachers)
            return True
        return False
    
    def remove_teachers(self, teachers: Iterable[Teacher]):
        for t in teachers:
            self.busymap['teachers'][t] -= 1
            if self.busymap['teachers'][t] <= 0:
                del self.busymap['teachers'][t]  
    
    def remove_students(self, students: Iterable[Student]):
        for s in students:
            self.busymap['students'][s] -= 1
            if self.busymap['students'][s] <= 0:
                del self.busymap['students'][s]  
                
    def get_cell_conflicts(self) -> dict[str, dict]:
        cell_conflicts = {'students': {}, 'teachers': {}}

        for category in ['students', 'teachers']:
            for participant, count in self.busymap[category].items():
                if count > 1:
                    if category == 'students':
                        clashing_lessons = [l for l in self.lessons if participant in l.students]
                    else:
                        clashing_lessons = [l for l in self.lessons if participant in l.teachers]
                    y_val = count - 1 
                    cell_conflicts[category][participant] = {
                        'y_val': y_val,
                        'lessons': clashing_lessons
                    }
        return cell_conflicts