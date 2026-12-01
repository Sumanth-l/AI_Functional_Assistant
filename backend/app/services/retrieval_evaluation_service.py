"""Custom evidence-retrieval metrics and Task_Tracker questions based on imported files."""
from ..models import ImportedRepositoryFile


TASK_TRACKER_EVALUATION = [
    {"question": "Which function filters tasks assigned to the current user?", "relevant_paths": ["client/frontend/src/features/tasks/tasksSlice.js"]},
    {"question": "Which HTTP route deletes a task?", "relevant_paths": ["server/routes/taskRoute.js"]},
    {"question": "Where does the task form reject an empty title?", "relevant_paths": ["client/frontend/src/components/AddTaskForm.jsx", "server/routes/taskRoute.js"]},
    {"question": "Which values are allowed for task status and what is the default?", "relevant_paths": ["server/models/task.js", "client/frontend/src/pages/TaskDetailPage.jsx"]},
    {"question": "How is a task assigned to a user when it is created?", "relevant_paths": ["client/frontend/src/components/AddTaskForm.jsx", "server/routes/taskRoute.js", "server/models/task.js"]},
    {"question": "How does the assigned to me filter work across the task screen and state selector?", "relevant_paths": ["client/frontend/src/pages/TaskListPage.jsx", "client/frontend/src/features/tasks/tasksSlice.js"]},
    {"question": "Which model stores the assigneeId and dueDate fields?", "relevant_paths": ["server/models/task.js"]},
    {"question": "What user roles and authorization checks are implemented?", "relevant_paths": ["server/models/user.js", "server/routes/userRoute.js", "server/routes/taskRoute.js"]},
]


def score_retrieval(dataset, retrieve, *, k=5, file_lookup=None):
    rows, recall_total, precision_total, reciprocal_total = [], 0.0, 0.0, 0.0
    citation_valid, citation_total = 0, 0
    for item in dataset:
        results = retrieve(item["question"]) or []
        paths = list(dict.fromkeys(result.get("file_path") for result in results if result.get("file_path")))[:k]
        relevant = set(item["relevant_paths"])
        hits = [index for index, path in enumerate(paths, start=1) if path in relevant]
        recall = len(set(paths) & relevant) / max(1, len(relevant))
        precision = len(set(paths) & relevant) / max(1, min(k, len(paths)))
        reciprocal = 1 / hits[0] if hits else 0.0
        recall_total += recall
        precision_total += precision
        reciprocal_total += reciprocal
        for result in results[:k]:
            path = result.get("file_path")
            start, end = result.get("start_line"), result.get("end_line")
            if path and start and end:
                citation_total += 1
                lines = file_lookup.get(path) if file_lookup else None
                if lines is not None and 1 <= start <= end <= lines:
                    citation_valid += 1
        rows.append({"question": item["question"], f"recall_at_{k}": round(recall, 4),
                     f"precision_at_{k}": round(precision, 4), "reciprocal_rank": round(reciprocal, 4),
                     "retrieved_paths": paths, "relevant_paths": sorted(relevant)})
    count = max(1, len(rows))
    return {"question_count": len(rows), f"recall_at_{k}": round(recall_total / count, 4),
        f"precision_at_{k}": round(precision_total / count, 4), "mrr": round(reciprocal_total / count, 4),
        "citation_source_accuracy": round(citation_valid / max(1, citation_total), 4),
        "citation_references_checked": citation_total, "per_question": rows}


def imported_file_line_counts(repository_id, branch_name, commit_sha):
    rows = ImportedRepositoryFile.query.filter_by(repository_import_id=repository_id,
        branch_name=branch_name, commit_sha=commit_sha).all()
    return {row.path: len((row.content or "").splitlines()) for row in rows}
