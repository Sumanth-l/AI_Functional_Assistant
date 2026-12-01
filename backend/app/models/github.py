from datetime import datetime, timezone

from ..extensions import db


def utc_now():
    return datetime.now(timezone.utc)


class GitHubConnection(db.Model):
    __tablename__ = "github_connections"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    github_user_id = db.Column(db.BigInteger, nullable=False)
    github_login = db.Column(db.String(255), nullable=False)
    avatar_url = db.Column(db.String(2048), nullable=True)
    encrypted_access_token = db.Column(db.Text, nullable=False)
    encrypted_refresh_token = db.Column(db.Text, nullable=True)
    token_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    refresh_token_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    status = db.Column(db.String(32), nullable=False, default="connected")
    connected_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    user = db.relationship("User", back_populates="github_connection")


class GitHubOAuthState(db.Model):
    __tablename__ = "github_oauth_states"

    id = db.Column(db.Integer, primary_key=True)
    state_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)

    user = db.relationship("User", back_populates="github_oauth_states")


class RepositoryImport(db.Model):
    __tablename__ = "repository_imports"
    __table_args__ = (
        db.CheckConstraint(
            "import_status IN ('pending', 'processing', 'completed', 'failed', 'connected')",
            name="ck_repository_imports_status",
        ),
        db.CheckConstraint(
            "ingestion_status IN ('not_started', 'preparing', 'fetching_tree', 'downloading', 'saving', 'completed', 'failed')",
            name="ck_repository_imports_ingestion_status",
        ),
        db.Index(
            "uq_repository_imports_user_repo_unassigned",
            "connected_by_user_id",
            "github_repository_id",
            unique=True,
            postgresql_where=db.text("project_id IS NULL AND connected_by_user_id IS NOT NULL"),
            sqlite_where=db.text("project_id IS NULL AND connected_by_user_id IS NOT NULL"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, unique=True)
    connected_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    github_owner = db.Column(db.String(255), nullable=False)
    repository_name = db.Column(db.String(255), nullable=False)
    github_repository_id = db.Column(db.BigInteger, nullable=False)
    repository_url = db.Column(db.String(2048), nullable=False)
    description = db.Column(db.Text, nullable=True)
    selected_branch = db.Column(db.String(512), nullable=False)
    default_branch = db.Column(db.String(512), nullable=False)
    latest_commit_sha = db.Column(db.String(64), nullable=True)
    visibility = db.Column(db.String(16), nullable=False)
    import_status = db.Column(db.String(16), nullable=False, default="pending")
    last_imported_commit_sha = db.Column(db.String(64), nullable=True)
    last_imported_at = db.Column(db.DateTime(timezone=True), nullable=True)
    file_count = db.Column(db.Integer, nullable=False, default=0)
    total_bytes = db.Column(db.BigInteger, nullable=False, default=0)
    error_message = db.Column(db.String(500), nullable=True)
    ingestion_status = db.Column(db.String(24), nullable=False, default="not_started")
    ingestion_stage = db.Column(db.String(32), nullable=True)
    files_discovered = db.Column(db.Integer, nullable=False, default=0)
    files_supported = db.Column(db.Integer, nullable=False, default=0)
    files_downloaded = db.Column(db.Integer, nullable=False, default=0)
    files_skipped = db.Column(db.Integer, nullable=False, default=0)
    ingestion_progress = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    project = db.relationship("Project", back_populates="repository_import")
    connected_by_user = db.relationship("User", foreign_keys=[connected_by_user_id])
    files = db.relationship(
        "ImportedRepositoryFile",
        back_populates="repository_import",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def to_summary(self):
        return {
            "id": self.id,
            "project_id": self.project_id,
            "owner": self.github_owner,
            "repository_name": self.repository_name,
            "repository_id": self.github_repository_id,
            "repository_url": self.repository_url,
            "full_name": f"{self.github_owner}/{self.repository_name}",
            "description": self.description,
            "selected_branch": self.selected_branch,
            "default_branch": self.default_branch,
            "latest_commit_sha": self.latest_commit_sha or self.last_imported_commit_sha,
            "visibility": self.visibility,
            "connected_by_user_id": self.connected_by_user_id,
            "repository_status": self.import_status,
            "import_status": self.import_status,
            "last_imported_commit_sha": self.last_imported_commit_sha,
            "last_imported_at": self.last_imported_at.isoformat() if self.last_imported_at else None,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "error_message": self.error_message,
            "ingestion_status": self.ingestion_status,
            "ingestion_stage": self.ingestion_stage,
            "files_discovered": self.files_discovered,
            "files_supported": self.files_supported,
            "files_downloaded": self.files_downloaded,
            "files_skipped": self.files_skipped,
            "ingestion_progress": self.ingestion_progress,
        }


class ImportedRepositoryFile(db.Model):
    __tablename__ = "imported_repository_files"
    __table_args__ = (
        db.UniqueConstraint(
            "repository_import_id", "branch_name", "commit_sha", "path",
            name="uq_imported_repository_files_repo_branch_commit_path",
        ),
        db.Index("ix_imported_repository_files_branch_commit", "repository_import_id", "branch_name", "commit_sha"),
    )

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    repository_import_id = db.Column(
        db.Integer,
        db.ForeignKey("repository_imports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    path = db.Column(db.String(2048), nullable=False)
    file_name = db.Column(db.String(255), nullable=True)
    file_extension = db.Column(db.String(32), nullable=True)
    language = db.Column(db.String(32), nullable=True)
    sha256 = db.Column(db.String(64), nullable=False)
    github_blob_sha = db.Column(db.String(64), nullable=True)
    size_bytes = db.Column(db.Integer, nullable=False)
    content = db.Column(db.Text, nullable=False)
    branch_name = db.Column(db.String(512), nullable=True)
    commit_sha = db.Column(db.String(64), nullable=True)
    imported_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    repository_import = db.relationship("RepositoryImport", back_populates="files")
    project = db.relationship("Project", foreign_keys=[project_id])

    def to_summary(self, *, include_content=False):
        result = {
            "id": self.id,
            "repository_id": self.repository_import_id,
            "project_id": self.project_id,
            "file_path": self.path,
            "file_name": self.file_name,
            "file_extension": self.file_extension,
            "file_size": self.size_bytes,
            "language": self.language,
            "branch_name": self.branch_name,
            "commit_sha": self.commit_sha,
            "sha256": self.sha256,
            "created_at": self.imported_at.isoformat() if self.imported_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_content:
            result["file_content"] = self.content
        return result
