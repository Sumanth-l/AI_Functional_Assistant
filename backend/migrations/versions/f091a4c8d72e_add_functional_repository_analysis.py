"""add versioned functional repository analysis records

Revision ID: f091a4c8d72e
Revises: e284c1a9f052
Create Date: 2026-12-01
"""
from alembic import op
import sqlalchemy as sa


revision = "f091a4c8d72e"
down_revision = "e284c1a9f052"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "functional_analyses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("technical_analysis_id", sa.Integer(), sa.ForeignKey("repository_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("branch_name", sa.String(512), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(48), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("application_purpose", sa.Text(), nullable=True),
        sa.Column("business_domain", sa.String(200), nullable=True),
        sa.Column("overview_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("role_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("files_examined", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("feature_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rule_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("workflow_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("relationship_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.String(500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("repository_import_id", "commit_sha", "version", name="uq_functional_analyses_repo_commit_version"),
        sa.CheckConstraint("status IN ('queued', 'processing', 'completed', 'failed')", name="ck_functional_analyses_status"),
    )
    op.create_index("ix_functional_analyses_repository_import_id", "functional_analyses", ["repository_import_id"])
    op.create_index("ix_functional_analyses_project_id", "functional_analyses", ["project_id"])
    op.create_index("ix_functional_analyses_technical_analysis_id", "functional_analyses", ["technical_analysis_id"])
    op.create_index("ix_functional_analyses_project_commit", "functional_analyses", ["project_id", "commit_sha"])

    op.create_table(
        "functional_features",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("feature_key", sa.String(200), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("user_actions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("frontend_components", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("api_endpoints", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("backend_services", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("database_models", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("validations", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence_status", sa.String(32), nullable=False, server_default="confirmed"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "feature_key", name="uq_functional_features_analysis_key"),
    )
    op.create_index("ix_functional_features_analysis_id", "functional_features", ["analysis_id"])
    op.create_index("ix_functional_features_repository_import_id", "functional_features", ["repository_import_id"])
    op.create_index("ix_functional_features_project_id", "functional_features", ["project_id"])
    op.create_index("ix_functional_features_module_id", "functional_features", ["module_id"])
    op.create_index("ix_functional_features_project", "functional_features", ["project_id"])

    op.create_table(
        "business_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rule_key", sa.String(250), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("rule_type", sa.String(48), nullable=False),
        sa.Column("evidence_status", sa.String(32), nullable=False, server_default="confirmed"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "rule_key", name="uq_business_rules_analysis_key"),
        sa.CheckConstraint("evidence_status IN ('confirmed', 'possible_interpretation')", name="ck_business_rules_evidence_status"),
    )
    op.create_index("ix_business_rules_analysis_id", "business_rules", ["analysis_id"])
    op.create_index("ix_business_rules_repository_import_id", "business_rules", ["repository_import_id"])
    op.create_index("ix_business_rules_project_id", "business_rules", ["project_id"])
    op.create_index("ix_business_rules_module_id", "business_rules", ["module_id"])
    op.create_index("ix_business_rules_project", "business_rules", ["project_id"])

    op.create_table(
        "functional_user_roles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("role_name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("permissions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence_status", sa.String(32), nullable=False, server_default="confirmed"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "role_name", name="uq_functional_user_roles_analysis_name"),
    )
    op.create_index("ix_functional_user_roles_analysis_id", "functional_user_roles", ["analysis_id"])
    op.create_index("ix_functional_user_roles_repository_import_id", "functional_user_roles", ["repository_import_id"])
    op.create_index("ix_functional_user_roles_project_id", "functional_user_roles", ["project_id"])
    op.create_index("ix_functional_user_roles_project", "functional_user_roles", ["project_id"])

    op.create_table(
        "functional_workflows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("workflow_key", sa.String(200), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("trigger", sa.String(300), nullable=False),
        sa.Column("evidence_status", sa.String(32), nullable=False, server_default="confirmed"),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("analysis_id", "workflow_key", name="uq_functional_workflows_analysis_key"),
    )
    op.create_index("ix_functional_workflows_analysis_id", "functional_workflows", ["analysis_id"])
    op.create_index("ix_functional_workflows_repository_import_id", "functional_workflows", ["repository_import_id"])
    op.create_index("ix_functional_workflows_project_id", "functional_workflows", ["project_id"])
    op.create_index("ix_functional_workflows_module_id", "functional_workflows", ["module_id"])
    op.create_index("ix_functional_workflows_project", "functional_workflows", ["project_id"])

    op.create_table(
        "functional_workflow_steps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workflow_id", sa.Integer(), sa.ForeignKey("functional_workflows.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("actor_action", sa.String(300), nullable=False),
        sa.Column("system_action", sa.Text(), nullable=False),
        sa.Column("api_endpoint", sa.String(512), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.UniqueConstraint("workflow_id", "step_order", name="uq_functional_workflow_steps_order"),
    )
    op.create_index("ix_functional_workflow_steps_workflow_id", "functional_workflow_steps", ["workflow_id"])
    op.create_index("ix_functional_workflow_steps_repository_import_id", "functional_workflow_steps", ["repository_import_id"])
    op.create_index("ix_functional_workflow_steps_project_id", "functional_workflow_steps", ["project_id"])

    op.create_table(
        "functional_module_relationships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("analysis_id", sa.Integer(), sa.ForeignKey("functional_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("repository_import_id", sa.Integer(), sa.ForeignKey("repository_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("source_module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_module_id", sa.Integer(), sa.ForeignKey("repository_modules.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_type", sa.String(48), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.UniqueConstraint("analysis_id", "source_module_id", "target_module_id", "relationship_type", name="uq_functional_module_relationship"),
    )
    op.create_index("ix_functional_module_relationships_analysis_id", "functional_module_relationships", ["analysis_id"])
    op.create_index("ix_functional_module_relationships_repository_import_id", "functional_module_relationships", ["repository_import_id"])
    op.create_index("ix_functional_module_relationships_project_id", "functional_module_relationships", ["project_id"])
    op.create_index("ix_functional_module_relationships_source_module_id", "functional_module_relationships", ["source_module_id"])
    op.create_index("ix_functional_module_relationships_target_module_id", "functional_module_relationships", ["target_module_id"])
    op.create_index("ix_functional_module_relationships_project", "functional_module_relationships", ["project_id"])


def downgrade():
    op.drop_table("functional_module_relationships")
    op.drop_table("functional_workflow_steps")
    op.drop_table("functional_workflows")
    op.drop_table("functional_user_roles")
    op.drop_table("business_rules")
    op.drop_table("functional_features")
    op.drop_table("functional_analyses")
