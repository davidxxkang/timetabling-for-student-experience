import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="Lesson & Group Data Generator",
    page_icon="📚",
    layout="wide",
)

st.title("Timetabling & Group Configurator")

if "lessons" not in st.session_state:
    st.session_state.lessons = pd.DataFrame(
        columns=[
            "Lesson Name",
            "Periods",
            "Credits (Optional)",
            "Students",
            "Teachers",
        ]
    )

if "student_groups" not in st.session_state:
    st.session_state.student_groups = {}

if "teacher_groups" not in st.session_state:
    st.session_state.teacher_groups = {}

if "time_groups" not in st.session_state:
    st.session_state.time_groups = {}

if "form_key" not in st.session_state:
    st.session_state.form_key = 0


def get_all_individual_students():
    unique = set()
    for s_list in st.session_state.lessons["Students"]:
        if isinstance(s_list, list):
            unique.update(s_list)
    for g_members in st.session_state.student_groups.values():
        unique.update(g_members)
    return sorted(list(unique))


def get_all_individual_teachers():
    unique = set()
    for t_list in st.session_state.lessons["Teachers"]:
        if isinstance(t_list, list):
            unique.update(t_list)
    for g_members in st.session_state.teacher_groups.values():
        unique.update(g_members)
    return sorted(list(unique))


def add_lesson():
    k = st.session_state.form_key
    name = st.session_state.get(f"name_{k}", "").strip()

    if name:
        periods = st.session_state.get(f"periods_{k}", 1)
        credits_val = st.session_state.get(f"credits_{k}", 0.0)

        selected_students = st.session_state.get(f"students_sel_{k}", [])
        selected_teachers = st.session_state.get(f"teachers_sel_{k}", [])

        selected_s_groups = st.session_state.get(f"sgroups_sel_{k}", [])
        selected_t_groups = st.session_state.get(f"tgroups_sel_{k}", [])

        raw_new_students = st.session_state.get(f"new_students_{k}", "")
        new_students = [s.strip() for s in raw_new_students.split(",") if s.strip()]

        raw_new_teachers = st.session_state.get(f"new_teachers_{k}", "")
        new_teachers = [t.strip() for t in raw_new_teachers.split(",") if t.strip()]

        final_students = set(selected_students + new_students)
        for sg in selected_s_groups:
            final_students.update(st.session_state.student_groups.get(sg, []))

        final_teachers = set(selected_teachers + new_teachers)
        for tg in selected_t_groups:
            final_teachers.update(st.session_state.teacher_groups.get(tg, []))

        new_entry = pd.DataFrame(
            [
                {
                    "Lesson Name": name,
                    "Periods": periods,
                    "Credits (Optional)": credits_val if credits_val > 0 else None,
                    "Students": sorted(list(final_students)),
                    "Teachers": sorted(list(final_teachers)),
                }
            ]
        )

        st.session_state.lessons = pd.concat(
            [st.session_state.lessons, new_entry], ignore_index=True
        )

        st.session_state.form_key += 1
        st.toast(f"Added lesson: {name}", icon="✅")
    else:
        st.toast("Please supply a valid Lesson Name.", icon="⚠️")


tab_times, tab_groups, tab_lessons, tab_rules = st.tabs([
    "1. ⏰ Configure Times", 
    "2. 👥 Define Groups", 
    "3. 📚 Define Lessons", 
    "4. ⚙️ Declare Rules"
])

with tab_times:
    st.subheader("Time Slots & Constraints")
    col_t1, col_t2 = st.columns([1, 1], gap="large")
    
    with col_t1:
        with st.form("create_time_group_form", clear_on_submit=True):
            tg_name = st.text_input("Time Group Name *", placeholder="e.g. Morning Block, Period 1-3")
            tg_slots = st.text_input("Time Slots / Periods (comma-separated)", placeholder="08:00-08:45, 08:50-09:35")
            
            if st.form_submit_button("Save Time Group"):
                if tg_name.strip():
                    slots_list = [s.strip() for s in tg_slots.split(",") if s.strip()]
                    st.session_state.time_groups[tg_name.strip()] = slots_list
                    st.toast(f"Saved Time Group '{tg_name.strip()}'!", icon="✅")
                    st.rerun()
                else:
                    st.toast("Please enter a group name.", icon="⚠️")

    with col_t2:
        st.subheader("Existing Time Groups")
        if st.session_state.time_groups:
            for g_name, slots in st.session_state.time_groups.items():
                with st.expander(f"**{g_name}** ({len(slots)} slots)", expanded=True):
                    st.write(", ".join(slots) if slots else "_No slots assigned_")
                    if st.button("Delete Group", key=f"del_timeg_{g_name}"):
                        del st.session_state.time_groups[g_name]
                        st.rerun()
        else:
            st.info("No time groups created yet.")

with tab_groups:
    st.info("This is a place to define your students, teachers, and groups. If you do not need any groups, simply define all students and teachers in one group.")
    subtab_students, subtab_teachers = st.tabs(["🎓 Student Groups", "👨‍🏫 Teacher Groups"])

    with subtab_students:
        col_form, col_display = st.columns([1, 1], gap="large")

        with col_form:
            st.subheader("Create / Update Student Group")
            existing_students = get_all_individual_students()

            with st.form("create_student_group_form", clear_on_submit=True):
                sg_name = st.text_input("Group Name *", placeholder="e.g. Grade 11-A")
                sg_raw_new = st.text_input("Add New Students (comma-separated)", placeholder="Dave, Eve")

                if st.form_submit_button("Save Student Group"):
                    if sg_name.strip():
                        new_members = [s.strip() for s in sg_raw_new.split(",") if s.strip()]
                        all_members = sorted(list(set(new_members)))
                        st.session_state.student_groups[sg_name.strip()] = all_members
                        st.toast(f"Saved Student Group '{sg_name.strip()}'!", icon="✅")
                        st.rerun()
                    else:
                        st.toast("Please enter a group name.", icon="⚠️")

        with col_display:
            st.subheader("Existing Student Groups")
            if st.session_state.student_groups:
                for g_name, members in st.session_state.student_groups.items():
                    with st.expander(f"**{g_name}** ({len(members)} students)", expanded=True):
                        st.write(", ".join(members) if members else "_No members assigned_")
                        if st.button("Delete Group", key=f"del_sg_{g_name}"):
                            del st.session_state.student_groups[g_name]
                            st.rerun()
            else:
                st.info("No student groups created yet.")

    with subtab_teachers:
        col_form, col_display = st.columns([1, 1], gap="large")

        with col_form:
            st.subheader("Create / Update Teacher Group")
            existing_teachers = get_all_individual_teachers()

            with st.form("create_teacher_group_form", clear_on_submit=True):
                tg_name = st.text_input("Group Name *", placeholder="e.g. Science Department")
                tg_raw_new = st.text_input("Add New Teachers (comma-separated)", placeholder="Prof. Miller")

                if st.form_submit_button("Save Teacher Group"):
                    if tg_name.strip():
                        new_members = [t.strip() for t in tg_raw_new.split(",") if t.strip()]
                        all_members = sorted(list(set(new_members)))
                        st.session_state.teacher_groups[tg_name.strip()] = all_members
                        st.toast(f"Saved Teacher Group '{tg_name.strip()}'!", icon="✅")
                        st.rerun()
                    else:
                        st.toast("Please enter a group name.", icon="⚠️")

        with col_display:
            st.subheader("Existing Teacher Groups")
            if st.session_state.teacher_groups:
                for g_name, members in st.session_state.teacher_groups.items():
                    with st.expander(f"**{g_name}** ({len(members)} teachers)", expanded=True):
                        st.write(", ".join(members) if members else "_No members assigned_")
                        if st.button("Delete Group", key=f"del_tg_{g_name}"):
                            del st.session_state.teacher_groups[g_name]
                            st.rerun()
            else:
                st.info("No teacher groups created yet.")

with tab_lessons:
    st.subheader("Add New Lesson")
    k = st.session_state.form_key

    known_students = get_all_individual_students()
    known_teachers = get_all_individual_teachers()
    student_group_options = list(st.session_state.student_groups.keys())
    teacher_group_options = list(st.session_state.teacher_groups.keys())

    with st.form("add_lesson_form", clear_on_submit=True):
        r1_col1, r1_col2, r1_col3, r1_col4, r1_col5 = st.columns([8, 1, 5, 1, 5])
        with r1_col1:
            st.text_input("Lesson Name *", key=f"name_{k}", placeholder="e.g. AP Physics C")
        with r1_col3:
            st.number_input("Weekly Periods", min_value=1, max_value=20, value=2, step=1, key=f"periods_{k}")
        with r1_col5:
            st.number_input("Credits (Optional)", min_value=0.0, max_value=10.0, value=0.0, step=0.5, key=f"credits_{k}")

        st.markdown("---")

        st.markdown("**Assign Students**")
        s_col1, s_col2, s_col3 = st.columns([2, 2, 2])
        with s_col1:
            st.multiselect("Select Existing Students", options=known_students, key=f"students_sel_{k}")
        with s_col2:
            st.multiselect("Select Student Groups", options=student_group_options, key=f"sgroups_sel_{k}")
        with s_col3:
            st.text_input("Or Add New (comma-separated)", key=f"new_students_{k}", placeholder="Alice, Bob")

        st.markdown("**Assign Teachers**")
        t_col1, t_col2, t_col3 = st.columns([2, 2, 2])
        with t_col1:
            st.multiselect("Select Existing Teachers", options=known_teachers, key=f"teachers_sel_{k}")
        with t_col2:
            st.multiselect("Select Teacher Groups", options=teacher_group_options, key=f"tgroups_sel_{k}")
        with t_col3:
            st.text_input("Or Add New (comma-separated)", key=f"new_teachers_{k}", placeholder="Dr. Smith")

        st.form_submit_button("Add Lesson to Schedule", on_click=add_lesson)

    st.divider()

    st.subheader("Configured Lessons Overview")

    edited_df = st.data_editor(
        st.session_state.lessons,
        num_rows="dynamic",
        column_config={
            "Lesson Name": st.column_config.TextColumn("Lesson Name", required=True),
            "Periods": st.column_config.NumberColumn("Periods", min_value=1, step=1),
            "Credits (Optional)": st.column_config.NumberColumn("Credits", min_value=0.0, step=0.5, format="%.1f"),
            "Students": st.column_config.ListColumn("Enrolled Students"),
            "Teachers": st.column_config.ListColumn("Assigned Teachers"),
        },
        width='stretch',
        key="lessons_editor",
    )

    st.session_state.lessons = edited_df

    if not edited_df.empty:
        st.download_button(
            label="Export Timetable Specification (CSV)",
            data=edited_df.to_csv(index=False).encode("utf-8"),
            file_name="timetable_spec.csv",
            mime="text/csv",
        )

with tab_rules:
    st.subheader("Rules & Declarations")
    st.info("Configure scheduling rules, max consecutive hours, and conflict constraints using defined groups.")