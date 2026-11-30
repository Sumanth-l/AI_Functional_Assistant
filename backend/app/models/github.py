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
            "import_status IN ('pending', 'processing', 'completed', 'failed')",
            name="ck_repository_imports_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, unique=True)
    github_owner = db.Column(db.String(255), nullable=False)
    repository_name = db.Column(db.String(255), nullable=False)
    github_repository_id = db.Column(db.BigInteger, nullable=False)
    repository_url = db.Column(db.String(2048), nullable=False)
    selected_branch = db.Column(db.String(512), nullable=False)
    default_branch = db.Column(db.String(512), nullable=False)
    visibility = db.Column(db.String(16), nullable=False)
    import_status = db.Column(db.String(16), nullable=False, default="pending")
    last_imported_commit_sha = db.Column(db.String(64), nullable=True)
    last_imported_at = db.Column(db.DateTime(timezone=True), nullable=True)
    file_count = db.Column(db.Integer, nullable=False, default=0)
    total_bytes = db.Column(db.BigInteger, nullable=False, default=0)
    error_message = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    project = db.relationship("Project", back_populates="repository_import")
    files = db.relationship(
        "ImportedRepositoryFile",
        back_populates="repository_import",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def to_summary(self):
        return {
            "id": self.id,
            "owner": self.github_owner,
            "repository_name": self.repository_name,
            "repository_id": self.github_repository_id,
            "repository_url": self.repository_url,
            "selected_branch": self.selected_branch,
            "default_branch": self.default_branch,
            "visibility": self.visibility,
            "import_status": self.import_status,
            "last_imported_commit_sha": self.last_imported_commit_sha,
            "last_imported_at": self.last_imported_at.isoformat() if self.last_imported_at else None,
            "file_count": self.file_count,
            "total_bytes": self.total_bytes,
            "error_message": self.error_message,
        }


class ImportedRepositoryFile(db.Model):
    __tablename__ = "imported_repository_files"
    __table_args__ = (
        db.UniqueConstraint("repository_import_id", "path", name="uq_imported_repository_files_import_path"),
    )

    id = db.Column(db.BigInteger, primary_key=True)
    repository_import_id = db.Column(
        db.Integer,
        db.ForeignKey("repository_imports.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    path = db.Column(db.String(2048), nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False)
    content = db.Column(db.Text, nullable=False)
    imported_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    repository_import = db.relationship("RepositoryImport", back_populates="files")
