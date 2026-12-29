import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tyrantera.core.db import Base, CreatedMixin, IdMixin
from tyrantera.core.queue import WorkMixin


class Harness(IdMixin, CreatedMixin, Base):
    """The harness itself. Its configuration lives in revisions; `head_revision` is the latest."""

    __tablename__ = "harnesses"
    __table_args__ = (
        # Target for the composite foreign key that pins a revision to its harness's workspace.
        UniqueConstraint("workspace_id", "id"),
        Index(None, "workspace_id", "updated_at", "id"),
        CheckConstraint("head_revision >= 1", name="head_positive"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"], ["projects.workspace_id", "projects.id"]
        ),
        Index(None, "project_id"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    # Null when it is in none, and open to the whole workspace.
    project_id: Mapped[uuid.UUID | None]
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
    """One finished execution of a revision."""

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
        CheckConstraint("num_nonnulls(user_id, access_key_id) = 1", name="one_caller"),
        Index(None, "harness_id", "started_at"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    revision: Mapped[int] = mapped_column(Integer)
    # The stage that was asked to run. None when the revision was.
    stage: Mapped[str | None] = mapped_column(String(20))
    # Who asked: a person or an application, never both.
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    access_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("access_keys.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(200))
    # None when the process that made them is gone.
    model_calls: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # The part of the input that the provider had cached, if it said.
    cached_tokens: Mapped[int | None] = mapped_column(Integer)
    # An estimate from list prices at the time, so a later price change does not rewrite it.
    cost_usd: Mapped[float | None] = mapped_column(Double)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    cut_off: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # What was sent and accepted. Only for harnesses that ask for it to be stored.
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), deferred=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Release(IdMixin, Base):
    """One change to what a stage runs. Append-only: the latest one for a stage is in force."""

    __tablename__ = "releases"
    __table_args__ = (
        UniqueConstraint("harness_id", "number"),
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
        CheckConstraint(
            "(kind = 'withdrawn') = (revision IS NULL)", name="withdrawn_has_no_revision"
        ),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    number: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int | None] = mapped_column(Integer)
    replaced: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(500))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccessKey(IdMixin, Base):
    """Lets an application run one stage of one harness. Only the SHA-256 of the key is stored."""

    __tablename__ = "access_keys"
    __table_args__ = (
        UniqueConstraint("key_hash"),
        ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            ondelete="CASCADE",
        ),
        Index(None, "harness_id"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    stage: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(80))
    key_hash: Mapped[str] = mapped_column(String(64))
    # The last characters, to tell keys apart.
    ending: Mapped[str] = mapped_column(String(4))
    runs_per_minute: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Kept once revoked, so earlier runs still say which key asked for them.
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdempotentCall(IdMixin, Base):
    """A call that came with an Idempotency-Key, and its encrypted answer. Kept for 24 hours."""

    __tablename__ = "idempotent_calls"
    __table_args__ = (
        UniqueConstraint("access_key_id", "key_hash"),
        CheckConstraint("(key_id IS NULL) = (sealed IS NULL)", name="sealed_with_a_key"),
        Index(None, "created_at"),
    )

    access_key_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("access_keys.id", ondelete="CASCADE")
    )
    key_hash: Mapped[str] = mapped_column(String(64))
    body_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Kept fresh while the run goes on. A stale one means that its process is gone.
    alive_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The answer, once there is one, and which key encrypted it.
    key_id: Mapped[str | None] = mapped_column(String(200))
    sealed: Mapped[bytes | None] = mapped_column(LargeBinary)


class BackgroundRun(WorkMixin, Base):
    """A run that an application comes back for. Its id is that of the run.

    The rows that have not ended are the queue. The others are kept for 24 hours, for their answer.
    """

    __tablename__ = "background_runs"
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
        CheckConstraint("(key_id IS NULL) = (sealed IS NULL)", name="sealed_with_a_key"),
        CheckConstraint("ended_at IS NOT NULL OR sealed IS NOT NULL", name="open_has_input"),
        Index("ix_background_runs_queue", "created_at", postgresql_where=text("ended_at IS NULL")),
        Index(
            "ix_background_runs_waiting",
            "workspace_id",
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(None, "ended_at"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    access_key_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("access_keys.id", ondelete="CASCADE")
    )
    # Fixed when it was asked for, so a later release does not change it.
    revision: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When a process first ran it. None if it never got that far.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Encrypted: the input until it has ended, and then the answer. And which key did that.
    key_id: Mapped[str | None] = mapped_column(String(200))
    sealed: Mapped[bytes | None] = mapped_column(LargeBinary)


class PromptFragment(IdMixin, CreatedMixin, Base):
    """Prompt text that harnesses share. Harnesses refer to its name, so it cannot be renamed."""

    __tablename__ = "prompt_fragments"
    __table_args__ = (
        UniqueConstraint("workspace_id", "name"),
        CheckConstraint("head_revision >= 1", name="head_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(300))
    head_revision: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PromptFragmentRevision(IdMixin, CreatedMixin, Base):
    """One saved text of a fragment. Immutable: a database trigger rejects UPDATE."""

    __tablename__ = "prompt_fragment_revisions"
    __table_args__ = (
        UniqueConstraint("fragment_id", "number"),
        CheckConstraint("number >= 1", name="number_positive"),
    )

    fragment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("prompt_fragments.id", ondelete="CASCADE")
    )
    number: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(String(200))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class CaseSet(IdMixin, Base):
    """A named group of test cases. An evaluation runs one."""

    __tablename__ = "test_sets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("harness_id", "name"),
        # Lets a case prove that its set belongs to the same harness.
        UniqueConstraint("harness_id", "id"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(String(100))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EvaluationCase(IdMixin, Base):
    """One thing a harness should do. Evaluations keep their own copy, so editing is safe."""

    __tablename__ = "evaluation_cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "harness_id"],
            ["harnesses.workspace_id", "harnesses.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["harness_id", "set_id"], ["test_sets.harness_id", "test_sets.id"], ondelete="CASCADE"
        ),
        Index(None, "set_id", "created_at", "id"),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    set_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(String(200))
    tags: Mapped[list[str]] = mapped_column(JSONB)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Evaluation(WorkMixin, Base):
    """One revision run against every test case that a set had at the time. Also its own queue."""

    __tablename__ = "evaluations"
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
        # One at a time, whichever server process it runs in.
        Index(
            "uq_evaluations_running",
            "workspace_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID]
    harness_id: Mapped[uuid.UUID]
    revision: Mapped[int] = mapped_column(Integer)
    # Not a foreign key: the evaluation outlives the set.
    set_id: Mapped[uuid.UUID]
    set_name: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why it was interrupted.
    note: Mapped[str | None] = mapped_column(Text)


class EvaluationResult(IdMixin, Base):
    """One case of one evaluation, with the case as it was. Pending until it has run."""

    __tablename__ = "evaluation_results"
    __table_args__ = (UniqueConstraint("evaluation_id", "position"),)

    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluations.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    # Not a foreign key: the result outlives the case.
    case_id: Mapped[uuid.UUID]
    case_name: Mapped[str] = mapped_column(String(200))
    case_tags: Mapped[list[str]] = mapped_column(JSONB)
    case_content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    case_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    output: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # An estimate from list prices at the time, so a later price change does not rewrite it.
    cost_usd: Mapped[float | None] = mapped_column(Double)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class Credential(IdMixin, CreatedMixin, Base):
    """An API key for one server. The key itself is encrypted, and no route returns it."""

    __tablename__ = "credentials"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))
    origin: Mapped[str] = mapped_column(String(300))
    header: Mapped[str] = mapped_column(String(100))
    scheme: Mapped[str] = mapped_column(String(20))
    key_id: Mapped[str] = mapped_column(String(200))
    sealed: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class ReviewWebhook(IdMixin, CreatedMixin, Base):
    """Where a workspace is told that a run waits for a reviewer. Its address is encrypted."""

    __tablename__ = "review_webhooks"
    __table_args__ = (UniqueConstraint("workspace_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    # All of the address that is ever shown.
    host: Mapped[str] = mapped_column(String(300))
    key_id: Mapped[str] = mapped_column(String(200))
    sealed: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    # What came of the last message.
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_detail: Mapped[str | None] = mapped_column(Text)
