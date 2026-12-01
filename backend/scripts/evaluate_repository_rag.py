"""Evaluate retrieval against an explicit repository-specific source-path dataset."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import create_app
from app.extensions import db
from app.models import KnowledgeBaseBuild, RepositoryImport
from app.services.hybrid_retrieval_service import search_knowledge_base
from app.services.embedding_service import embedding_is_configured
from app.services.retrieval_evaluation_service import TASK_TRACKER_EVALUATION, imported_file_line_counts, score_retrieval


parser = argparse.ArgumentParser()
parser.add_argument("--repository-id", type=int, required=True)
parser.add_argument("--output", default="evaluation/rag_retrieval_report.json")
args = parser.parse_args()

app = create_app()
with app.app_context():
    repository = db.session.get(RepositoryImport, args.repository_id)
    if not repository:
        raise SystemExit("Repository not found or not accessible in this database.")
    build = KnowledgeBaseBuild.query.filter_by(repository_import_id=repository.id,
        commit_sha=repository.last_imported_commit_sha).order_by(KnowledgeBaseBuild.version.desc()).first()
    if not build:
        raise SystemExit("Build the repository knowledge base before evaluating retrieval.")
    line_counts = imported_file_line_counts(repository.id, build.branch_name, build.commit_sha)

    def retrieve(question):
        result = search_knowledge_base(repository, build, question)
        return result["results"]

    report = score_retrieval(TASK_TRACKER_EVALUATION, retrieve, k=5, file_lookup=line_counts)
    report.update({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repository": repository.to_summary()["full_name"],
        "repository_id": repository.id,
        "branch_name": build.branch_name,
        "commit_sha": build.commit_sha,
        "index_status": build.status,
        "embedding_model": build.embedding_model,
        "embedding_dimensions": build.embedding_dimensions,
        "embedding_provider": app.config.get("RAG_EMBEDDING_PROVIDER", "openai_compatible"),
        "reranker_model": build.reranker_model,
        "reranker_configured": bool(app.config.get("RAG_RERANK_BASE_URL")),
        "embedding_configured": embedding_is_configured(),
        "embedding_model_comparison": {
            "alternative": "voyage-code-4",
            "status": "not_run",
            "reason": "The alternative provider was not configured; no second model is mixed into this vector index.",
        },
        "limitations": [
            "Metrics describe the active retrieval path and repository-specific labels, not answer-generation quality.",
            "Keyword-only results do not measure semantic embedding or reranker quality.",
            "Recall and precision depend on the listed relevant source paths in this small evaluation set.",
        ],
    })
    output_path = (Path(__file__).resolve().parent.parent / args.output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({"report_path": str(output_path), **{key: report[key] for key in
        ("question_count", "recall_at_5", "precision_at_5", "mrr", "citation_source_accuracy",
         "citation_references_checked", "index_status", "embedding_configured", "reranker_configured")}}, indent=2))
