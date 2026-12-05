from datetime import datetime, timezone

from ..extensions import db


def _utc_now():
    return datetime.now(timezone.utc)


class RepositoryProcessingRun(db.Model):
    """Durable orchestration state scoped to one repository snapshot."""
    __tablename__ = "repository_processing_runs"
    __table_args__ = (
        db.UniqueConstraint("repository_import_id", "commit_sha", name="uq_repository_processing_repo_commit"),
        db.CheckConstraint("status IN ('queued','processing','failed','ready')", name="ck_repository_processing_status"),
        db.Index("ix_repository_processing_project_commit", "project_id", "commit_sha"),
    )

    id = db.Column(db.Integer, primary_key=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    branch_name = db.Column(db.String(512), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="queued")
    current_stage = db.Column(db.String(32), nullable=False, default="metadata")
    failure_stage = db.Column(db.String(32), nullable=True)
    stages_json = db.Column(db.JSON, nullable=False, default=dict)
    error_message = db.Column(db.String(500), nullable=True)
    worker_token = db.Column(db.String(36), nullable=True)
    worker_lease_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now)

    repository = db.relationship("RepositoryImport")

    def to_dict(self):
        stop_requested_message = "Processing stop requested by user."
        stopped_message = "Processing was stopped by the user. Completed work was preserved."
        return {
            "id": self.id,
            "repository_id": self.repository_import_id,
            "project_id": self.project_id,
            "commit_sha": self.commit_sha,
            "branch_name": self.branch_name,
            "status": self.status,
            "current_stage": self.current_stage,
            "failure_stage": self.failure_stage,
            "stages": self.stages_json or {},
            "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "ready_for_questions": self.status == "ready",
            "cancellation_requested": bool(self.status in {"queued", "processing"}
                and (self.error_message or "").startswith(stop_requested_message)),
            "stopped_by_user": self.status == "failed" and self.error_message == stopped_message,
        }
