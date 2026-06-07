from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request, send_file, url_for

from .audio import determine_flags, extension_for_upload, relative_paths, save_raw_file, transcode_to_wav
from .extensions import db
from .models import SessionPrompt, Take
from .utils import current_session_prompt, require_recording_session, utcnow

api_bp = Blueprint("api", __name__, url_prefix="/api")


def _take_payload(take: Take, participant_code: str, token: str) -> dict:
    return {
        "id": take.id,
        "take_number": take.take_number,
        "duration_ms": take.duration_ms,
        "status": take.status,
        "auto_flags": take.auto_flags.split(",") if take.auto_flags else [],
        "playback_url": url_for(
            "api.play_take", participant_code=participant_code, token=token, take_id=take.id
        ),
    }


def _state_payload(recording_session, participant_code: str, token: str) -> dict:
    total = len(recording_session.session_prompts)
    current = current_session_prompt(recording_session)
    completed_count = sum(1 for item in recording_session.session_prompts if item.takes)
    if current is None:
        return {
            "completed": True,
            "participant_code": participant_code,
            "total": total,
            "completed_count": completed_count,
        }
    return {
        "completed": recording_session.status == "completed",
        "participant_code": participant_code,
        "total": total,
        "completed_count": completed_count,
        "position": current.sequence,
        "prompt": {
            "session_prompt_id": current.id,
            "entity_id": current.prompt.entity_id,
            "romanized": current.prompt.romanized,
        },
        "participant_selected_take_id": current.participant_selected_take_id,
        "takes": [_take_payload(take, participant_code, token) for take in current.takes],
    }


@api_bp.get("/s/<participant_code>/<token>/state")
def state(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    if recording_session.consent_at is None:
        return jsonify({"error": "Consent is required."}), 403
    return jsonify(_state_payload(recording_session, participant_code, token))


@api_bp.post("/s/<participant_code>/<token>/takes")
def upload_take(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    current = current_session_prompt(recording_session)
    if current is None or recording_session.status == "completed":
        return jsonify({"error": "This recording session is complete."}), 409
    try:
        submitted_prompt_id = int(request.form.get("session_prompt_id", ""))
    except ValueError:
        return jsonify({"error": "Invalid prompt identifier."}), 400
    if submitted_prompt_id != current.id:
        return jsonify({"error": "Prompt changed before the recording was uploaded. Please record again."}), 409
    audio_file = request.files.get("audio")
    if audio_file is None:
        return jsonify({"error": "No audio file was uploaded."}), 400
    mime_type = (request.form.get("mime_type") or audio_file.mimetype or "application/octet-stream").lower()
    try:
        client_duration = int(float(request.form.get("duration_ms", "0"))) or None
    except ValueError:
        client_duration = None
    interrupted = request.form.get("interrupted") == "1"
    take_number = len(current.takes) + 1
    extension = extension_for_upload(audio_file, mime_type)
    raw_relative, wav_relative = relative_paths(recording_session, current, take_number, extension)
    size_bytes = save_raw_file(audio_file, raw_relative)
    processed_path, probed_duration = transcode_to_wav(raw_relative, wav_relative)
    duration_ms = probed_duration or client_duration
    take = Take(
        session_prompt_id=current.id,
        take_number=take_number,
        raw_path=str(raw_relative),
        processed_path=processed_path,
        original_filename=audio_file.filename,
        mime_type=mime_type,
        duration_ms=duration_ms,
        size_bytes=size_bytes,
        status="recorded",
        auto_flags=determine_flags(duration_ms, size_bytes, interrupted),
    )
    db.session.add(take)
    db.session.flush()
    current.participant_selected_take_id = take.id
    current.status = "recorded"
    current.completed_at = utcnow()
    db.session.commit()
    return jsonify(
        {
            "take": _take_payload(take, participant_code, token),
            "state": _state_payload(recording_session, participant_code, token),
        }
    ), 201


@api_bp.post("/s/<participant_code>/<token>/select")
def select_take(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    data = request.get_json(silent=True) or {}
    try:
        session_prompt_id = int(data.get("session_prompt_id"))
        take_id = int(data.get("take_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid take selection."}), 400
    item = SessionPrompt.query.filter_by(id=session_prompt_id, session_id=recording_session.id).first()
    take = Take.query.filter_by(id=take_id, session_prompt_id=session_prompt_id).first()
    if item is None or take is None:
        return jsonify({"error": "Take not found."}), 404
    item.participant_selected_take_id = take.id
    item.status = "recorded"
    db.session.commit()
    return jsonify(_state_payload(recording_session, participant_code, token))


@api_bp.post("/s/<participant_code>/<token>/navigate")
def navigate(participant_code: str, token: str):
    recording_session = require_recording_session(participant_code, token)
    data = request.get_json(silent=True) or {}
    direction = data.get("direction")
    current = current_session_prompt(recording_session)
    total = len(recording_session.session_prompts)
    if direction == "next":
        if current is None:
            return jsonify(_state_payload(recording_session, participant_code, token))
        if current.participant_selected_take_id is None:
            return jsonify({"error": "Record and select at least one take before continuing."}), 409
        if recording_session.current_position >= total - 1:
            recording_session.current_position = total
            recording_session.status = "completed"
            recording_session.completed_at = utcnow()
        else:
            recording_session.current_position += 1
    elif direction == "previous":
        if recording_session.current_position > 0:
            recording_session.current_position -= 1
            if recording_session.status == "completed":
                recording_session.status = "active"
                recording_session.completed_at = None
    else:
        return jsonify({"error": "Invalid navigation direction."}), 400
    db.session.commit()
    return jsonify(_state_payload(recording_session, participant_code, token))


@api_bp.get("/s/<participant_code>/<token>/takes/<int:take_id>/audio")
def play_take(participant_code: str, token: str, take_id: int):
    recording_session = require_recording_session(participant_code, token)
    take = (
        Take.query.join(Take.session_prompt)
        .filter(Take.id == take_id, SessionPrompt.session_id == recording_session.id)
        .first()
    )
    if take is None:
        return jsonify({"error": "Take not found."}), 404
    path = Path(current_app.config["STORAGE_ROOT"]) / "raw" / take.raw_path
    if not path.exists():
        return jsonify({"error": "Audio file missing."}), 404
    return send_file(path, mimetype=take.mime_type, conditional=True)
