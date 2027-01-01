"""Green only if the four real templates come out equal on every side, and the
side with CHG-1324 also regenerates them one after another in one process."""
import json, sys
from pathlib import Path

folder, tasks = Path(sys.argv[1]), sys.argv[2:]
read = lambda name: json.loads((folder / name).read_text("utf-8"))
problems = []
for task in tasks:
    row = {side: read(f"{side}-{task}.json")[task] for side in ("main", "base", "ref", "tip")}
    row["ref en un proceso"], row["tip en un proceso"] = (read(f"{s}-juntas.json")[task] for s in ("ref", "tip"))
    hashes = {value.get("sha256") for value in row.values()}
    print(task, json.dumps(row, sort_keys=True))
    if None in hashes or len(hashes) != 1:
        problems.append(task)
for side in ("main", "base"):   # only recorded: this is what CHG-1324 corrects
    print("sin CHG-1324, en un proceso:", side, json.dumps(read(f"{side}-juntas.json"), sort_keys=True))
print("RESULTADO:", "DISTINTAS " + ",".join(problems) if problems else "CUATRO_PLANTILLAS_IGUALES")
sys.exit(bool(problems))
