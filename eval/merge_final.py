"""Final results = the current bot: the five questions rerun after the time-word change (fix/) replace the first run.
Writes answers_final.jsonl, scores_final.jsonl, accuracy_final.jsonl. Usage (from the repo root): ragasvenv/bin/python -I eval/merge_final.py"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
for name in ("answers", "scores", "accuracy"):
    rows = {r["id"]: r for r in map(json.loads, open(os.path.join(HERE, f"{name}.jsonl")))}
    fix = {r["id"]: r for r in map(json.loads, open(os.path.join(HERE, "fix", f"{name}.jsonl")))}
    assert set(fix) == {7, 19, 37, 42, 47} and set(rows) == set(range(1, 51)), (name, sorted(fix), len(rows))
    rows.update(fix)
    with open(os.path.join(HERE, f"{name}_final.jsonl"), "w") as f:
        for i in sorted(rows):
            f.write(json.dumps(rows[i], ensure_ascii=False) + "\n")
    print(name, len(rows))
