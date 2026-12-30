import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from tyrantera.core.db import Base, CreatedMixin, IdMixin


class Role(StrEnum):
    owner = "owner"
    admin = "admin"
    developer = "developer"
    evaluator = "evaluator"
    operator = "operator"
    viewer = "viewer"


# What someone can be in a project. Owners and admins of the workspace are over all projects.
PROJECT_ROLES = (Role.developer, Role.evaluator, Role.operator, Role.viewer)


class User(IdMixin, CreatedMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
    )

    email: Mapped[str] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))


class UserSession(IdMixin, CreatedMixin, Base):
    """A signed-in browser. Only the SHA-256 of the cookie token is stored."""

    __tablename__ = "user_sessions"
    __table_args__ = (UniqueConstraint("token_hash"), Index(None, "user_id"))

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LoginFailure(IdMixin, CreatedMixin, Base):
    __tablename__ = "login_failures"
    __table_args__ = (Index(None, "email", "created_at"),)

    email: Mapped[str] = mapped_column(String(320))


class Workspace(IdMixin, CreatedMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(80))


class Membership(CreatedMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        CheckConstraint(
            "role IN ({})".format(", ".join(f"'{r.value}'" for r in Role)), name="role_known"
        ),
        Index(None, "user_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(20))


class Project(IdMixin, CreatedMixin, Base):
    """Some of a workspace's harnesses, for which people can have another role."""

    __tablename__ = "projects"
    __table_args__ = (
        # Target for the composite foreign keys that keep a project to its own workspace.
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "name"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300))
    # Only its members, and owners and admins of the workspace, know that a private one exists.
    private: Mapped[bool]


class ProjectMember(CreatedMixin, Base):
    """The role that counts in this project, instead of the one in the workspace."""

    __tablename__ = "project_members"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="CASCADE",
        ),
        # Whoever leaves the workspace leaves its projects.
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["memberships.workspace_id", "memberships.user_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "role IN ({})".format(", ".join(f"'{r.value}'" for r in PROJECT_ROLES)),
            name="role_known",
        ),
        Index(None, "workspace_id", "user_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    workspace_id: Mapped[uuid.UUID]
    role: Mapped[str] = mapped_column(String(20))
