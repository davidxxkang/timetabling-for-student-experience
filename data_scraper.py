import pandas as pd
from pathlib import Path
import re
from collections import defaultdict


# 1. CONFIGURATION
# ===================================================
FOLDER_PATH = Path(r"C:\Users\golde\Downloads\schedule")  # local folder containing .xlsx files
OUTPUT_FILE_STUDENTS = "student_lesson_list_full.csv"           # student list output
OUTPUT_FILE_CLASSES  = "class_occurrences_per_week.csv"   # class frequency output
OUTPUT_FILE_TEACHERS = "teacher_lesson_list.csv"           # teacher list output
# ===================================================

# 2. Helper function to clean student name from filename
def clean_student_name(filename: str) -> str:
    name = filename.rsplit(".", 1)[0]
    match = re.search(r"Student Schedule - (.+?)\s*\([^)]*\d{4}-\d{2}-\d{2}", name)
    if not match:
        match = re.search(r"Student Schedule\s*-\s*(.+)", name)
    if not match:
        return filename
    raw = match.group(1).strip()
    
    #remove ending
    raw = re.sub(r"\s+as of\s+\d{4}-\d{2}-\d{2}$", "", raw, flags=re.I)
    #reformat grades
    raw = re.sub(r"(\d+)(?:st|nd|rd|th)\s*Grade", r"G\1", raw, flags=re.I)
    return raw.strip()

# 3. Iterate through all .xlsx files in the folder
results = []
class_info = {}
teacher_classes = defaultdict(set)
files = list(FOLDER_PATH.glob("*.xlsx"))
print(f"Found {len(files)} file(s). Extracting Column C (from row 5 down)...\n")

for file in files:
    original_name = file.name
    student_name = clean_student_name(original_name)
    print(f"-> {student_name}")
    try:
        # Read the Excel file (first sheet by default)
        df = pd.read_excel(file, sheet_name=0, header=None)

        # Column C is index 2 (0-based)
        column_c = df.iloc[:, 2].astype(str).tolist()

        # Start from row 5 → index 4
        values_from_row5 = column_c[4:] if len(column_c) >= 5 else []

        clean_values = [v.strip() for v in values_from_row5 if v.strip()]
        print(clean_values)
        
        for cls in clean_values:
            class_info[cls] = clean_values.count(cls)
        
        clean_values = list(set(clean_values))  # remove duplicates
        joined = "_".join(clean_values)
        results.append({
            "name": student_name,
            "Class": joined
        })
    except Exception as e:
        print(f"    Error reading {original_name}: {e}")
        
    try:
        df = pd.read_excel(file, sheet_name=0, header=None)
        for i in range(4, len(df)):
            course = str(df.iloc[i, 2]).strip() if pd.notna(df.iloc[i, 2]) else ''
            teacher = str(df.iloc[i, 3]).strip() if pd.notna(df.iloc[i, 3]) else ''
            if course and teacher:
                teacher_classes[teacher].add(course)
    except Exception as e:
        print(f"    Error reading {original_name}: {e}")

# 4. Save results
if results:
    df_out = pd.DataFrame(results)
    
     # Extract grade marker (e.g. G8) from the student name
    df_out["GradeMarker"] = df_out["name"].str.extract(r"(G\d+)", expand=False)

    # Convert grade to numeric for sorting
    df_out["grade"] = df_out["GradeMarker"].str.extract(r"G(\d+)", expand=False).astype(float)

    # Sort by grade number, then by student name
    df_out = df_out.sort_values(by=["grade", "name"], ascending=[True, True])

    g1_5  = df_out[(df_out["grade"] >= 1) & (df_out["grade"] <= 5)].drop(columns=["GradeMarker"])
    g6_8  = df_out[(df_out["grade"] >= 6) & (df_out["grade"] <= 8)].drop(columns=["GradeMarker"])
    g9_12 = df_out[(df_out["grade"] >= 9) & (df_out["grade"] <= 12)].drop(columns=["GradeMarker"])
    df_out_clean = df_out.drop(columns=["GradeMarker"])
    
    
    # Save each to its own file
    g1_5.to_csv("student_lesson_list_el.csv", index=False)
    g6_8.to_csv("student_lesson_list_ms.csv", index=False)
    g9_12.to_csv("student_lesson_list_hs.csv", index=False)
    df_out_clean.to_csv(OUTPUT_FILE_STUDENTS, index=False)
    print(f"\nDone! Extracted {len(df_out)} rows in total.")
    print(f"G1-5: {len(g1_5)} rows")
    print(f"G6-8: {len(g6_8)} rows")
    print(f"G9-12: {len(g9_12)} rows")
    print(f"Saved → {OUTPUT_FILE_STUDENTS}")
else:
    print("No data found in column C (row 5 and below) in any file.")
    
if class_info:
    df_out = pd.DataFrame(
        [{"Class": cls, "periods": count} for cls, count in class_info.items()]
    ).sort_values(by="Class", ascending=[True])
    df_out.to_csv(OUTPUT_FILE_CLASSES, index=False)
    print(f"\nDone! Counted {len(df_out)} unique classes.")
    print(f"Saved → {OUTPUT_FILE_CLASSES}")
else:
    print("No class data found in any file.")

if teacher_classes:
    results = []
    for teacher, classes in teacher_classes.items():
        sorted_classes = sorted(classes)
        joined = "_".join(sorted_classes)
        results.append({
            "teacher": teacher,
            "Class": joined
        })
    df_out = pd.DataFrame(results).sort_values(by="teacher")
    df_out.to_csv(OUTPUT_FILE_TEACHERS, index=False)
    print(f"\nDone! Extracted {len(df_out)} teachers.")
    print(f"Saved → {OUTPUT_FILE_TEACHERS}")
else:
    print("No teacher data found.")