from __future__ import annotations

from datetime import datetime, timezone

from .extensions import db


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Dataset(db.Model):
    __tablename__ = "datasets"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), nullable=False, unique=True, index=True)
    name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    prompts = db.relationship(
        "Prompt", back_populates="dataset", cascade="all, delete-orphan", order_by="Prompt.sequence"
    )
    sessions = db.relationship("RecordingSession", back_populates="dataset")


class Prompt(db.Model):
    __tablename__ = "prompts"
    __table_args__ = (
        db.UniqueConstraint("dataset_id", "entity_id", name="uq_prompt_dataset_entity"),
        db.UniqueConstraint("dataset_id", "sequence", name="uq_prompt_dataset_sequence"),
    )

    id = db.Column(db.Integer, primary_key=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("datasets.id"), nullable=False, index=True)
    entity_id = db.Column(db.String(128), nullable=False)
    korean = db.Column(db.String(255), nullable=False)
    romanized = db.Column(db.String(255), nullable=False)
    category = db.Column(db.String(128), nullable=True)
    sequence = db.Column(db.Integer, nullable=False)

    dataset = db.relationship("Dataset", back_populates="prompts")


class Participant(db.Model):
    __tablename__ = "participants"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    sessions = db.relationship("RecordingSession", back_populates="participant")


class RecordingSession(db.Model):
    __tablename__ = "recording_sessions"
    __table_args__ = (
        db.UniqueConstraint("dataset_id", "participant_id", name="uq_dataset_participant_session"),
    )

    id = db.Column(db.Integer, primary_key=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("datasets.id"), nullable=False, index=True)
    participant_id = db.Column(db.Integer, db.ForeignKey("participants.id"), nullable=False, index=True)
    access_token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    status = db.Column(db.String(32), nullable=False, default="assigned")
    current_position = db.Column(db.Integer, nullable=False, default=0)
    consent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    dataset = db.relationship("Dataset", back_populates="sessions")
    participant = db.relationship("Participant", back_populates="sessions")
    session_prompts = db.relationship(
        "SessionPrompt",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="SessionPrompt.sequence",
    )


class SessionPrompt(db.Model):
    __tablename__ = "session_prompts"
    __table_args__ = (
        db.UniqueConstraint("session_id", "prompt_id", name="uq_session_prompt"),
        db.UniqueConstraint("session_id", "sequence", name="uq_session_prompt_sequence"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("recording_sessions.id"), nullable=False, index=True)
    prompt_id = db.Column(db.Integer, db.ForeignKey("prompts.id"), nullable=False, index=True)
    sequence = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(32), nullable=False, default="not_started")
    participant_selected_take_id = db.Column(db.Integer, nullable=True)
    accepted_take_id = db.Column(db.Integer, nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)

    session = db.relationship("RecordingSession", back_populates="session_prompts")
    prompt = db.relationship("Prompt")
    takes = db.relationship(
        "Take", back_populates="session_prompt", cascade="all, delete-orphan", order_by="Take.take_number"
    )


class Take(db.Model):
    __tablename__ = "takes"
    __table_args__ = (
        db.UniqueConstraint("session_prompt_id", "take_number", name="uq_take_number"),
    )

    id = db.Column(db.Integer, primary_key=True)
    session_prompt_id = db.Column(db.Integer, db.ForeignKey("session_prompts.id"), nullable=False, index=True)
    take_number = db.Column(db.Integer, nullable=False)
    raw_path = db.Column(db.String(512), nullable=False)
    processed_path = db.Column(db.String(512), nullable=True)
    original_filename = db.Column(db.String(255), nullable=True)
    mime_type = db.Column(db.String(128), nullable=False)
    duration_ms = db.Column(db.Integer, nullable=True)
    size_bytes = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(32), nullable=False, default="recorded")
    auto_flags = db.Column(db.String(255), nullable=True)
    review_note = db.Column(db.String(512), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    session_prompt = db.relationship("SessionPrompt", back_populates="takes")
