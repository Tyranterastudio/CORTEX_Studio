import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tyrantera.core.db import Base, CreatedMixin, IdMixin


class Harness(IdMixin, CreatedMixin, Base):
    """The harness itself. Its configuration lives in revisions; `head_revision` is the latest."""

    __tablename__ = "harnesses"
    __table_args__ = (
        # Target for the composite foreign key that pins a revision to its harness's workspace.
        UniqueConstraint("workspace_id", "id"),
        Index(None, "workspace_id", "updated_at", "id"),
        CheckConstraint("head_revision >= 1", name="head_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="")
    head_revision: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HarnessRevision(IdMixin, CreatedMixin, Base):
    """One saved configuration. Immutable: a database trigger rejects UPDATE."""

    __tablename__ = "harness_revisions"
    __table_args__ = (
        UniqueConstraint("harness_id", "number"),
        ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("number >= 1", name="number_positive"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    number: Mapped[int] = mapped_column(Integer)
    schema_version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(200), default="")
    restored_from: Mapped[int | None] = mapped_column(Integer)
    error_count: Mapped[int] = mapped_column(Integer)
    warning_count: Mapped[int] = mapped_column(Integer)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class HarnessRun(IdMixin, Base):
    """One finished execution of a revision. Prompts and responses are not stored."""

    __tablename__ = "harness_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["harness_id", "revision"],
            ["harness_revisions.harness_id", "harness_revisions.number"],
            ondelete="CASCADE",
        ),
        Index(None, "harness_id", "started_at"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    revision: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(200))
    model_calls: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    cut_off: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
