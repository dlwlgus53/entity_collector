from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .extensions import db
from .utils import mark_session_started, require_recording_session, utcnow

participant_bp = Blueprint("participant", __name__)


@participant_bp.get("/s/<participant_code>/<token>")
def landing(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    total = len(recording_session.session_prompts)
    completed = sum(1 for item in recording_session.session_prompts if item.status in {"recorded", "completed"})
    return render_template(
        "participant/landing.html",
        recording_session=recording_session,
        token=token,
        total=total,
        completed=completed,
    )


@participant_bp.post("/s/<participant_code>/<token>/consent")
def consent(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    if request.form.get("consent") != "yes":
        flash("You must consent before starting the recording session.", "error")
        return redirect(url_for("participant.landing", participant_code=participant_code, token=token))
    if recording_session.consent_at is None:
        recording_session.consent_at = utcnow()
    if recording_session.status == "assigned":
        recording_session.status = "consented"
    db.session.commit()
    return redirect(url_for("participant.record", participant_code=participant_code, token=token))


@participant_bp.get("/s/<participant_code>/<token>/record")
def record(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    if recording_session.consent_at is None:
        return redirect(url_for("participant.landing", participant_code=participant_code, token=token))
    mark_session_started(recording_session)
    return render_template("participant/record.html", recording_session=recording_session, token=token)
