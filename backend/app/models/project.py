from datetime import datetime, timezone

from ..extensions import db


def utc_now():
    return datetime.now(timezone.utc)


class Project(db.Model):
    __tablename__ = "projects"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    repository_url = db.Column(db.String(2048), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    creator = db.relationship("User", back_populates="projects_created")
    memberships = db.relationship(
        "ProjectMember",
        back_populates="project",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    repository_import = db.relationship(
        "RepositoryImport",
        back_populates="project",
        cascade="all, delete-orphan",
        uselist=False,
        passive_deletes=True,
    )

    def to_public_dict(self, *, user_role=None, member_count=None):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "repository_url": self.repository_url,
            "created_by": self.created_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "user_role": user_role,
            "member_count": member_count if member_count is not None else len(self.memberships),
            "repository_import": self.repository_import.to_summary() if self.repository_import else None,
        }


class ProjectMember(db.Model):
    __tablename__ = "project_members"
    __table_args__ = (
        db.UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
        db.CheckConstraint("role IN ('admin', 'member')", name="ck_project_members_role"),
    )

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = db.Column(db.String(16), nullable=False, default="member")
    assigned_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)

    project = db.relationship("Project", back_populates="memberships")
    user = db.relationship("User", back_populates="project_memberships")

    def to_public_dict(self):
        return {
            "id": self.user.id,
            "full_name": self.user.full_name,
            "email": self.user.email,
            "role": self.role,
            "assigned_at": self.assigned_at.isoformat() if self.assigned_at else None,
        }
