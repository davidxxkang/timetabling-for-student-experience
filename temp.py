from pathlib import Path

root = Path("")
target_name = "candidate_reason_counter.json"

matches = root.rglob(target_name)

for match in matches:
    print(match)
    if match.is_file():
        match.unlink(missing_ok=True)