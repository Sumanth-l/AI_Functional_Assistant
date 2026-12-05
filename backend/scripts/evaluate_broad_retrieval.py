"""Offline planning/diversity smoke evaluation; no DB, embedding, or LLM calls."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.query_understanding_service import understand_query
from app.services.retrieval_utils import select_diverse_candidates


MODULES = {
    "auth": "Authentication supports user registration and register users, newly registered accounts, login, password verification, and session tokens.",
    "tasks": "Task management supports creating tasks, assigning owners, updating status, and due dates.",
    "reports": "Reports summarize task activity and provide reporting views.",
}

QUESTIONS = [
    ("What future enhancements can be done for this application?", "broad", 3),
    ("Give an overview of the application", "broad", 3),
    ("What are the main capabilities of this app?", "broad", 3),
    ("How does login work?", "auth", 1),
    ("How are users registered?", "auth", 1),
    ("What happens when a task is assigned?", "tasks", 1),
    ("How can I update a task status?", "tasks", 1),
    ("How are payments refunded?", "absent", 0),
    ("Explain the missing feature for payroll processing", "absent", 0),
    ("What improvements could be made to task management?", "enhancement", 1),
    ("What impact would adding reporting have?", "enhancement", 1),
    ("Recommend improvements to authentication", "enhancement", 1),
    ("Explain the system architecture", "architecture", 3),
    ("Which technologies and components make up the application?", "architecture", 3),
    ("How do the main modules interact?", "architecture", 3),
]


def _rows_for(plan):
    terms = set(plan["topic_terms"])
    if plan["scope"] in {"broad_overview", "architecture", "module_inventory"}:
        chosen = list(MODULES)
    elif not terms:
        chosen = list(MODULES)
    else:
        chosen = [name for name, text in MODULES.items()
            if any(term in text.casefold() or term in name for term in terms)]
    result = []
    for index, name in enumerate(chosen):
        chunk = SimpleNamespace(id=index, module_id=name, file_path=f"src/{name}/feature.ts",
            chunk_type="function", entity_name=name, original_content=MODULES[name],
            embedding={"auth": [1.0, 0.0, 0.0], "tasks": [0.0, 1.0, 0.0], "reports": [0.0, 0.0, 1.0]}[name])
        result.append({"chunk": chunk, "rrf_score": 1 / (index + 1)})
    return result


def main():
    failures = 0
    for question, expected, minimum in QUESTIONS:
        plan = understand_query(question)
        rows = _rows_for(plan)
        if plan["scope"] in {"broad_overview", "architecture", "enhancement"}:
            rows = select_diverse_candidates(rows, max_count=6, max_per_file=1,
                max_per_module=1, min_modules=3, mmr_penalty=0.35)
        names = list(dict.fromkeys(str(row["chunk"].module_id) for row in rows))
        if expected in {"broad", "architecture"}:
            passed = len(names) >= minimum
        elif expected == "absent":
            passed = not names
        elif expected == "auth":
            passed = bool(names) and names[0] == "auth"
        elif expected == "tasks":
            passed = bool(names) and names[0] == "tasks"
        else:
            passed = bool(names)
        failures += not passed
        print(f"{'PASS' if passed else 'FAIL'} | intent={plan['intent']} | scope={plan['scope']} | modules={names} | {question}")
    print(f"Evaluation: {len(QUESTIONS) - failures}/{len(QUESTIONS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
