from datetime import datetime, timezone
import json
import math

from sqlalchemy.types import TypeDecorator, UserDefinedType
from ..extensions import db


def utc_now():
    return datetime.now(timezone.utc)


class _PostgresVector(UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions):
        self.dimensions = dimensions

    def get_col_spec(self, **_kwargs):
        return f"VECTOR({self.dimensions})"


class EmbeddingVector(TypeDecorator):
    """Native pgvector storage in PostgreSQL and JSON-backed test storage in SQLite."""
    impl = db.Text
    cache_ok = True

    def __init__(self, dimensions):
        self.dimensions = dimensions
        super().__init__()

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(_PostgresVector(self.dimensions))
        return dialect.type_descriptor(db.JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if len(value) != self.dimensions:
            raise ValueError(f"Expected an embedding with {self.dimensions} dimensions.")
        vector = [float(item) for item in value]
        if not all(math.isfinite(item) for item in vector):
            raise ValueError("Embedding values must be finite numbers.")
        return "[" + ",".join(format(item, ".9g") for item in vector) + "]" if dialect.name == "postgresql" else vector

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            value = json.loads(value)
        return [float(item) for item in value]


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


class RepositoryAnalysis(db.Model):
    __tablename__ = "repository_analyses"
    __table_args__ = (
        db.UniqueConstraint("repository_import_id", "commit_sha", name="uq_repository_analyses_repository_commit"),
        db.Index("ix_repository_analyses_project_commit", "project_id", "commit_sha"),
    )

    id = db.Column(db.Integer, primary_key=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    branch_name = db.Column(db.String(512), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="queued")
    stage = db.Column(db.String(48), nullable=True)
    progress = db.Column(db.Integer, nullable=False, default=0)
    total_files = db.Column(db.Integer, nullable=False, default=0)
    analyzed_files = db.Column(db.Integer, nullable=False, default=0)
    failed_files = db.Column(db.Integer, nullable=False, default=0)
    language_counts = db.Column(db.JSON, nullable=False, default=dict)
    technologies = db.Column(db.JSON, nullable=False, default=list)
    file_results = db.Column(db.JSON, nullable=False, default=list)
    error_message = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    repository = db.relationship("RepositoryImport")
    modules = db.relationship("RepositoryModule", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)
    entities = db.relationship("CodeEntity", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self):
        return {
            "id": self.id, "repository_id": self.repository_import_id, "project_id": self.project_id,
            "commit_sha": self.commit_sha, "branch_name": self.branch_name, "status": self.status,
            "stage": self.stage, "progress": self.progress, "total_files": self.total_files,
            "analyzed_files": self.analyzed_files, "failed_files": self.failed_files,
            "language_counts": self.language_counts or {}, "technologies": self.technologies or [],
            "file_results": self.file_results or [],
            "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }


class RepositoryModule(db.Model):
    __tablename__ = "repository_modules"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "module_key", name="uq_repository_modules_analysis_key"),
        db.Index("ix_repository_modules_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    module_key = db.Column(db.String(512), nullable=False)
    name = db.Column(db.String(160), nullable=False)
    evidence_files = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("RepositoryAnalysis", back_populates="modules")

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "key": self.module_key,
                "name": self.name, "evidence_files": self.evidence_files or []}


class CodeEntity(db.Model):
    __tablename__ = "code_entities"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "file_path", "entity_type", "name", "line_start", "line_end", name="uq_code_entities_analysis_file_span"),
        db.Index("ix_code_entities_analysis_type", "analysis_id", "entity_type"),
        db.Index("ix_code_entities_project", "project_id"),
    )

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    file_path = db.Column(db.String(2048), nullable=False)
    entity_type = db.Column(db.String(48), nullable=False)
    name = db.Column(db.String(512), nullable=False)
    line_start = db.Column(db.Integer, nullable=False)
    line_end = db.Column(db.Integer, nullable=False)
    metadata_json = db.Column("metadata", db.JSON, nullable=False, default=dict)
    module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("RepositoryAnalysis", back_populates="entities")
    module = db.relationship("RepositoryModule")

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "file_path": self.file_path,
                "entity_type": self.entity_type, "name": self.name, "line_start": self.line_start,
                "line_end": self.line_end, "metadata": self.metadata_json or {}, "module_id": self.module_id}


class FunctionalAnalysis(db.Model):
    __tablename__ = "functional_analyses"
    __table_args__ = (
        db.UniqueConstraint("repository_import_id", "commit_sha", "version", name="uq_functional_analyses_repo_commit_version"),
        db.CheckConstraint("status IN ('queued', 'processing', 'completed', 'failed')", name="ck_functional_analyses_status"),
        db.Index("ix_functional_analyses_project_commit", "project_id", "commit_sha"),
    )

    id = db.Column(db.Integer, primary_key=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    technical_analysis_id = db.Column(db.Integer, db.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    branch_name = db.Column(db.String(512), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    status = db.Column(db.String(24), nullable=False, default="queued")
    stage = db.Column(db.String(48), nullable=True)
    progress = db.Column(db.Integer, nullable=False, default=0)
    application_purpose = db.Column(db.Text, nullable=True)
    business_domain = db.Column(db.String(200), nullable=True)
    overview_json = db.Column(db.JSON, nullable=False, default=dict)
    role_summary = db.Column(db.JSON, nullable=False, default=dict)
    files_examined = db.Column(db.Integer, nullable=False, default=0)
    feature_count = db.Column(db.Integer, nullable=False, default=0)
    rule_count = db.Column(db.Integer, nullable=False, default=0)
    workflow_count = db.Column(db.Integer, nullable=False, default=0)
    relationship_count = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    features = db.relationship("FunctionalFeature", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)
    rules = db.relationship("BusinessRule", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)
    roles = db.relationship("FunctionalUserRole", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)
    workflows = db.relationship("FunctionalWorkflow", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)
    module_relationships = db.relationship("FunctionalModuleRelationship", back_populates="analysis", cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self):
        return {
            "id": self.id, "repository_id": self.repository_import_id, "project_id": self.project_id,
            "technical_analysis_id": self.technical_analysis_id, "commit_sha": self.commit_sha,
            "branch_name": self.branch_name, "version": self.version, "status": self.status,
            "stage": self.stage, "progress": self.progress,
            "application_purpose": self.application_purpose, "business_domain": self.business_domain,
            "overview": self.overview_json or {}, "role_summary": self.role_summary or {},
            "files_examined": self.files_examined, "feature_count": self.feature_count,
            "rule_count": self.rule_count, "workflow_count": self.workflow_count,
            "relationship_count": self.relationship_count, "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }


class FunctionalFeature(db.Model):
    __tablename__ = "functional_features"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "feature_key", name="uq_functional_features_analysis_key"),
        db.Index("ix_functional_features_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True, index=True)
    feature_key = db.Column(db.String(200), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    user_actions = db.Column(db.JSON, nullable=False, default=list)
    frontend_components = db.Column(db.JSON, nullable=False, default=list)
    api_endpoints = db.Column(db.JSON, nullable=False, default=list)
    backend_services = db.Column(db.JSON, nullable=False, default=list)
    database_models = db.Column(db.JSON, nullable=False, default=list)
    validations = db.Column(db.JSON, nullable=False, default=list)
    evidence = db.Column(db.JSON, nullable=False, default=list)
    evidence_status = db.Column(db.String(32), nullable=False, default="confirmed")
    confidence = db.Column(db.Float, nullable=False, default=1.0)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("FunctionalAnalysis", back_populates="features")

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "module_id": self.module_id,
                "feature_key": self.feature_key, "name": self.name, "description": self.description,
                "user_actions": self.user_actions or [], "frontend_components": self.frontend_components or [],
                "api_endpoints": self.api_endpoints or [], "backend_services": self.backend_services or [],
                "database_models": self.database_models or [], "validations": self.validations or [],
                "evidence": self.evidence or [], "evidence_status": self.evidence_status, "confidence": self.confidence}


class BusinessRule(db.Model):
    __tablename__ = "business_rules"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "rule_key", name="uq_business_rules_analysis_key"),
        db.CheckConstraint("evidence_status IN ('confirmed', 'possible_interpretation')", name="ck_business_rules_evidence_status"),
        db.Index("ix_business_rules_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True, index=True)
    rule_key = db.Column(db.String(250), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    rule_type = db.Column(db.String(48), nullable=False)
    evidence_status = db.Column(db.String(32), nullable=False, default="confirmed")
    confidence = db.Column(db.Float, nullable=False, default=1.0)
    evidence = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("FunctionalAnalysis", back_populates="rules")

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "module_id": self.module_id,
                "rule_key": self.rule_key, "name": self.name, "description": self.description,
                "rule_type": self.rule_type, "evidence_status": self.evidence_status,
                "confidence": self.confidence, "evidence": self.evidence or []}


class FunctionalUserRole(db.Model):
    __tablename__ = "functional_user_roles"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "role_name", name="uq_functional_user_roles_analysis_name"),
        db.Index("ix_functional_user_roles_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    role_name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    permissions = db.Column(db.JSON, nullable=False, default=list)
    evidence = db.Column(db.JSON, nullable=False, default=list)
    evidence_status = db.Column(db.String(32), nullable=False, default="confirmed")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("FunctionalAnalysis", back_populates="roles")

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "role_name": self.role_name,
                "description": self.description, "permissions": self.permissions or [],
                "evidence": self.evidence or [], "evidence_status": self.evidence_status}


class FunctionalWorkflow(db.Model):
    __tablename__ = "functional_workflows"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "workflow_key", name="uq_functional_workflows_analysis_key"),
        db.Index("ix_functional_workflows_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True, index=True)
    workflow_key = db.Column(db.String(200), nullable=False)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    trigger = db.Column(db.String(300), nullable=False)
    evidence_status = db.Column(db.String(32), nullable=False, default="confirmed")
    evidence = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    analysis = db.relationship("FunctionalAnalysis", back_populates="workflows")
    steps = db.relationship("FunctionalWorkflowStep", back_populates="workflow", cascade="all, delete-orphan", passive_deletes=True, order_by="FunctionalWorkflowStep.step_order")

    def to_dict(self, *, include_steps=True):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "module_id": self.module_id,
                "workflow_key": self.workflow_key, "name": self.name, "description": self.description,
                "trigger": self.trigger, "evidence_status": self.evidence_status, "evidence": self.evidence or [],
                "steps": [step.to_dict() for step in self.steps] if include_steps else []}


class FunctionalWorkflowStep(db.Model):
    __tablename__ = "functional_workflow_steps"
    __table_args__ = (db.UniqueConstraint("workflow_id", "step_order", name="uq_functional_workflow_steps_order"),)

    id = db.Column(db.Integer, primary_key=True)
    workflow_id = db.Column(db.Integer, db.ForeignKey("functional_workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    step_order = db.Column(db.Integer, nullable=False)
    actor_action = db.Column(db.String(300), nullable=False)
    system_action = db.Column(db.Text, nullable=False)
    api_endpoint = db.Column(db.String(512), nullable=True)
    evidence = db.Column(db.JSON, nullable=False, default=list)

    workflow = db.relationship("FunctionalWorkflow", back_populates="steps")

    def to_dict(self):
        return {"id": self.id, "workflow_id": self.workflow_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha, "step_order": self.step_order,
                "actor_action": self.actor_action, "system_action": self.system_action,
                "api_endpoint": self.api_endpoint, "evidence": self.evidence or []}


class FunctionalModuleRelationship(db.Model):
    __tablename__ = "functional_module_relationships"
    __table_args__ = (
        db.UniqueConstraint("analysis_id", "source_module_id", "target_module_id", "relationship_type", name="uq_functional_module_relationship"),
        db.Index("ix_functional_module_relationships_project", "project_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    source_module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="CASCADE"), nullable=False, index=True)
    target_module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="CASCADE"), nullable=False, index=True)
    relationship_type = db.Column(db.String(48), nullable=False)
    evidence = db.Column(db.JSON, nullable=False, default=list)

    analysis = db.relationship("FunctionalAnalysis", back_populates="module_relationships")
    source_module = db.relationship("RepositoryModule", foreign_keys=[source_module_id])
    target_module = db.relationship("RepositoryModule", foreign_keys=[target_module_id])

    def to_dict(self):
        return {"id": self.id, "analysis_id": self.analysis_id, "repository_id": self.repository_import_id,
                "project_id": self.project_id, "commit_sha": self.commit_sha,
                "source_module": self.source_module.to_dict() if self.source_module else None,
                "target_module": self.target_module.to_dict() if self.target_module else None,
                "relationship_type": self.relationship_type, "evidence": self.evidence or []}


class KnowledgeBaseBuild(db.Model):
    __tablename__ = "knowledge_base_builds"
    __table_args__ = (
        db.CheckConstraint("status IN ('queued','processing','completed','partial','failed','paused','waiting_for_provider')", name="ck_knowledge_base_build_status"),
        db.UniqueConstraint("repository_import_id", "commit_sha", "embedding_model", "version", name="uq_knowledge_base_build_commit_version"),
        db.Index("ix_knowledge_base_build_project_commit", "project_id", "commit_sha"),
    )

    id = db.Column(db.Integer, primary_key=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    technical_analysis_id = db.Column(db.Integer, db.ForeignKey("repository_analyses.id", ondelete="SET NULL"), nullable=True)
    functional_analysis_id = db.Column(db.Integer, db.ForeignKey("functional_analyses.id", ondelete="SET NULL"), nullable=True)
    branch_name = db.Column(db.String(512), nullable=False)
    commit_sha = db.Column(db.String(64), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    embedding_model = db.Column(db.String(200), nullable=False)
    embedding_dimensions = db.Column(db.Integer, nullable=False)
    reranker_model = db.Column(db.String(200), nullable=False)
    status = db.Column(db.String(32), nullable=False, default="queued")
    stage = db.Column(db.String(64), nullable=True)
    progress = db.Column(db.Integer, nullable=False, default=0)
    source_chunk_count = db.Column(db.Integer, nullable=False, default=0)
    functional_chunk_count = db.Column(db.Integer, nullable=False, default=0)
    embeddings_generated = db.Column(db.Integer, nullable=False, default=0)
    failed_chunks = db.Column(db.Integer, nullable=False, default=0)
    skipped_chunks = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    worker_token = db.Column(db.String(36), nullable=True)
    worker_lease_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    chunks = db.relationship("RepositoryKnowledgeChunk", back_populates="build", cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self):
        return {"id": self.id, "repository_id": self.repository_import_id, "project_id": self.project_id,
                "branch_name": self.branch_name, "commit_sha": self.commit_sha, "version": self.version,
                "embedding_model": self.embedding_model, "embedding_dimensions": self.embedding_dimensions,
                "reranker_model": self.reranker_model, "status": self.status, "stage": self.stage,
                "progress": self.progress, "source_chunk_count": self.source_chunk_count,
                "functional_chunk_count": self.functional_chunk_count, "embeddings_generated": self.embeddings_generated,
                "failed_chunks": self.failed_chunks, "skipped_chunks": self.skipped_chunks,
                "error_message": self.error_message, "started_at": self.started_at.isoformat() if self.started_at else None,
                "completed_at": self.completed_at.isoformat() if self.completed_at else None}


class EmbeddingRequestEvent(db.Model):
    __tablename__ = "embedding_request_events"
    __table_args__ = (
        db.Index("ix_embedding_request_events_scope_time", "provider", "model", "created_at"),
    )

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    provider = db.Column(db.String(40), nullable=False)
    model = db.Column(db.String(200), nullable=False)
    item_count = db.Column(db.Integer, nullable=False)
    token_count = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)


class RepositoryKnowledgeChunk(db.Model):
    __tablename__ = "repository_knowledge_chunks"
    __table_args__ = (
        db.UniqueConstraint("repository_import_id", "branch_name", "commit_sha", "embedding_model", "content_hash", name="uq_repository_knowledge_chunk_snapshot_hash"),
        db.CheckConstraint("embedding_status IN ('pending','processing','completed','failed','rate_limited','parent_only','skipped_secret')", name="ck_repository_knowledge_embedding_status"),
        db.Index("ix_repository_knowledge_scope", "repository_import_id", "branch_name", "commit_sha", "embedding_status"),
        db.Index("ix_repository_knowledge_project", "project_id"),
        db.Index("ix_repository_knowledge_module", "module_id"),
    )

    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    build_id = db.Column(db.Integer, db.ForeignKey("knowledge_base_builds.id", ondelete="CASCADE"), nullable=False, index=True)
    repository_import_id = db.Column(db.Integer, db.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    commit_sha = db.Column(db.String(64), nullable=False)
    branch_name = db.Column(db.String(512), nullable=False)
    file_path = db.Column(db.String(2048), nullable=True)
    chunk_type = db.Column(db.String(48), nullable=False)
    entity_name = db.Column(db.String(512), nullable=True)
    module_id = db.Column(db.Integer, db.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True, index=True)
    parent_chunk_id = db.Column(db.BigInteger, db.ForeignKey("repository_knowledge_chunks.id", ondelete="SET NULL"), nullable=True, index=True)
    start_line = db.Column(db.Integer, nullable=True)
    end_line = db.Column(db.Integer, nullable=True)
    content_hash = db.Column(db.String(64), nullable=False)
    embedding_model = db.Column(db.String(200), nullable=False)
    embedding = db.Column(EmbeddingVector(1024), nullable=True)
    embedding_status = db.Column(db.String(24), nullable=False, default="pending")
    original_content = db.Column(db.Text, nullable=False)
    search_text = db.Column(db.Text, nullable=False)
    metadata_json = db.Column("metadata", db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    build = db.relationship("KnowledgeBaseBuild", back_populates="chunks")
    parent = db.relationship("RepositoryKnowledgeChunk", remote_side=[id], backref=db.backref("children", lazy="dynamic"))

    def to_dict(self, *, include_content=True):
        result = {"id": self.id, "repository_id": self.repository_import_id, "project_id": self.project_id,
                  "commit_sha": self.commit_sha, "branch_name": self.branch_name, "file_path": self.file_path,
                  "chunk_type": self.chunk_type, "entity_name": self.entity_name, "module_id": self.module_id,
                  "parent_chunk_id": self.parent_chunk_id, "start_line": self.start_line, "end_line": self.end_line,
                  "content_hash": self.content_hash, "embedding_model": self.embedding_model,
                  "embedding_status": self.embedding_status, "metadata": self.metadata_json or {}}
        if include_content:
            result["original_content"] = self.original_content
        return result
