from __future__ import annotations

import functools
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone

from flask import abort, current_app, redirect, request, session, url_for

from .extensions import db
from .models import Participant, RecordingSession, SessionPrompt

CODE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_code(raw: str, *, field_name: str = "code") -> str:
    value = (raw or "").strip()
    if not CODE_PATTERN.fullmatch(value):
        raise ValueError(f"{field_name} must contain only letters, numbers, '_' or '-' (max 64 characters).")
    return value


def issue_access_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def find_recording_session(participant_code: str, token: str) -> RecordingSession | None:
    return (
        RecordingSession.query.join(RecordingSession.participant)
        .filter(Participant.code == participant_code)
        .filter(RecordingSession.access_token_hash == token_digest(token))
        .first()
    )


def require_recording_session(participant_code: str, token: str) -> RecordingSession:
    recording_session = find_recording_session(participant_code, token)
    if recording_session is None:
        abort(404)
    return recording_session


def current_session_prompt(recording_session: RecordingSession) -> SessionPrompt | None:
    return (
        SessionPrompt.query.filter_by(
            session_id=recording_session.id, sequence=recording_session.current_position + 1
        ).first()
    )


def csrf_token() -> str:
    value = session.get("_csrf_token")
    if not value:
        value = secrets.token_urlsafe(24)
        session["_csrf_token"] = value
    return value


def validate_csrf() -> None:
    expected = session.get("_csrf_token", "")
    supplied = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token", "")
    if not expected or not hmac.compare_digest(expected, supplied):
        abort(400, description="Invalid CSRF token.")


def is_admin() -> bool:
    return bool(session.get("admin_authenticated"))


def admin_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin():
            return redirect(url_for("admin.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapped


def verify_admin_password(password: str) -> bool:
    configured = str(current_app.config["ADMIN_PASSWORD"])
    return hmac.compare_digest(password or "", configured)


def mark_session_started(recording_session: RecordingSession) -> None:
    if recording_session.started_at is None:
        recording_session.started_at = utcnow()
    if recording_session.status in {"assigned", "consented"}:
        recording_session.status = "active"
    db.session.commit()
