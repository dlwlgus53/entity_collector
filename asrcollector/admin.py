from __future__ import annotations

import csv
import io
import re
import secrets
import zipfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from .extensions import db
from .datasets import create_dataset_from_rows, read_prompt_rows
from .models import Dataset, Participant, Prompt, RecordingSession, SessionPrompt, Take
from .utils import (
    admin_required,
    issue_access_token,
    normalize_code,
    token_digest,
    utcnow,
    validate_csrf,
    verify_admin_password,
)

admin_bp = Blueprint("admin", __name__)


def _safe_next_url(value: str | None) -> str | None:
    if not value:
        return None
    host_url = urlparse(request.host_url)
    target = urlparse(urljoin(request.host_url, value))
    if target.scheme in {"http", "https"} and target.netloc == host_url.netloc:
        return target.path + (f"?{target.query}" if target.query else "")
    return None


def _dataset_context(dataset: Dataset, new_links: list[dict] | None = None) -> dict:
    sessions = RecordingSession.query.filter_by(dataset_id=dataset.id).order_by(RecordingSession.created_at).all()
    return {
        "dataset": dataset,
        "sessions": sessions,
        "prompt_count": Prompt.query.filter_by(dataset_id=dataset.id).count(),
        "new_links": new_links or [],
    }


@admin_bp.route("/", methods=["GET"])
def root():
    return redirect(url_for("admin.dashboard" if session.get("admin_authenticated") else "admin.login"))


@admin_bp.route("/admin/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        validate_csrf()
        if verify_admin_password(request.form.get("password", "")):
            session.clear()
            session["admin_authenticated"] = True
            session["_csrf_token"] = secrets.token_urlsafe(24)
            return redirect(_safe_next_url(request.args.get("next")) or url_for("admin.dashboard"))
        flash("관리자 비밀번호가 올바르지 않습니다.", "error")
    return render_template("admin/login.html")


@admin_bp.post("/admin/logout")
@admin_required
def logout():
    validate_csrf()
    session.clear()
    return redirect(url_for("admin.login"))


@admin_bp.get("/admin")
@admin_required
def dashboard():
    datasets = Dataset.query.order_by(Dataset.created_at.desc()).all()
    return render_template("admin/dashboard.html", datasets=datasets)


@admin_bp.route("/admin/datasets/new", methods=["GET", "POST"])
@admin_required
def new_dataset():
    if request.method == "GET":
        return render_template("admin/new_dataset.html")

    validate_csrf()
    csv_file = request.files.get("csv_file")
    name = (request.form.get("name") or "").strip()
    code_raw = (request.form.get("code") or "").strip()
    if not name or not csv_file or not csv_file.filename:
        flash("데이터셋 이름과 CSV 파일을 입력하세요.", "error")
        return render_template("admin/new_dataset.html"), 400
    try:
        code = normalize_code(code_raw or f"DS{utcnow().strftime('%Y%m%d%H%M%S')}", field_name="dataset code")
        if Dataset.query.filter_by(code=code).first():
            raise ValueError("이미 존재하는 데이터셋 코드입니다.")
        text = io.TextIOWrapper(csv_file.stream, encoding="utf-8-sig", newline="")
        rows = read_prompt_rows(text)
    except (UnicodeDecodeError, ValueError) as exc:
        flash(str(exc), "error")
        return render_template("admin/new_dataset.html"), 400

    dataset = create_dataset_from_rows(code=code, name=name, rows=rows)
    db.session.commit()
    flash(f"{len(rows)}개 prompt를 포함하는 데이터셋을 생성했습니다.", "success")
    return redirect(url_for("admin.dataset_detail", dataset_id=dataset.id))


@admin_bp.get("/admin/datasets/<int:dataset_id>")
@admin_required
def dataset_detail(dataset_id: int):
    dataset = db.get_or_404(Dataset, dataset_id)
    return render_template("admin/dataset_detail.html", **_dataset_context(dataset))


@admin_bp.post("/admin/datasets/<int:dataset_id>/participants")
@admin_required
def create_participant_links(dataset_id: int):
    validate_csrf()
    dataset = db.get_or_404(Dataset, dataset_id)
    raw_codes = request.form.get("participant_codes", "")
    candidate_codes = [value for value in re.split(r"[,\s]+", raw_codes) if value]
    if not candidate_codes:
        flash("참가자 번호를 하나 이상 입력하세요.", "error")
        return render_template("admin/dataset_detail.html", **_dataset_context(dataset)), 400

    prompts = Prompt.query.filter_by(dataset_id=dataset.id).order_by(Prompt.sequence).all()
    new_links: list[dict] = []
    try:
        seen: set[str] = set()
        for raw_code in candidate_codes:
            participant_code = normalize_code(raw_code, field_name="participant code")
            if participant_code in seen:
                continue
            seen.add(participant_code)
            participant = Participant.query.filter_by(code=participant_code).first()
            if participant is None:
                participant = Participant(code=participant_code)
                db.session.add(participant)
                db.session.flush()
            recording_session = RecordingSession.query.filter_by(
                dataset_id=dataset.id, participant_id=participant.id
            ).first()
            raw_token = issue_access_token()
            if recording_session is None:
                recording_session = RecordingSession(
                    dataset_id=dataset.id,
                    participant_id=participant.id,
                    access_token_hash=token_digest(raw_token),
                    status="assigned",
                    current_position=0,
                )
                db.session.add(recording_session)
                db.session.flush()
                db.session.add_all(
                    [
                        SessionPrompt(
                            session_id=recording_session.id,
                            prompt_id=prompt.id,
                            sequence=prompt.sequence,
                        )
                        for prompt in prompts
                    ]
                )
            else:
                recording_session.access_token_hash = token_digest(raw_token)
            relative_link = url_for(
                "participant.landing",
                participant_code=participant_code,
                token=raw_token,
            )
            public_base_url = current_app.config.get("PUBLIC_BASE_URL")
            link = f"{public_base_url}{relative_link}" if public_base_url else url_for(
                "participant.landing", participant_code=participant_code, token=raw_token, _external=True
            )
            new_links.append({"participant_code": participant_code, "link": link})
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return render_template("admin/dataset_detail.html", **_dataset_context(dataset)), 400

    flash("참가자 링크가 발급되었습니다. 기존 참가자를 다시 입력한 경우 이전 링크는 더 이상 유효하지 않습니다.", "success")
    return render_template("admin/dataset_detail.html", **_dataset_context(dataset, new_links))


@admin_bp.get("/admin/sessions/<int:session_id>/review")
@admin_required
def review_session(session_id: int):
    recording_session = db.get_or_404(RecordingSession, session_id)
    return render_template("admin/review_session.html", recording_session=recording_session)


@admin_bp.post("/admin/takes/<int:take_id>/decision")
@admin_required
def take_decision(take_id: int):
    validate_csrf()
    take = db.get_or_404(Take, take_id)
    decision = request.form.get("decision")
    note = (request.form.get("review_note") or "").strip() or None
    session_prompt = take.session_prompt
    if decision == "accept":
        session_prompt.accepted_take_id = take.id
        for sibling in session_prompt.takes:
            sibling.status = "accepted" if sibling.id == take.id else "recorded"
        take.review_note = note
    elif decision == "reject":
        take.status = "rejected"
        take.review_note = note
        if session_prompt.accepted_take_id == take.id:
            session_prompt.accepted_take_id = None
    else:
        flash("잘못된 검수 동작입니다.", "error")
        return redirect(url_for("admin.review_session", session_id=session_prompt.session_id)), 400
    db.session.commit()
    return redirect(url_for("admin.review_session", session_id=session_prompt.session_id))


@admin_bp.get("/admin/audio/<int:take_id>")
@admin_required
def admin_audio(take_id: int):
    take = db.get_or_404(Take, take_id)
    path = Path(current_app.config["STORAGE_ROOT"]) / "raw" / take.raw_path
    if not path.exists():
        return Response("Audio file missing.", status=404)
    return send_file(path, mimetype=take.mime_type, conditional=True)


@admin_bp.post("/admin/datasets/<int:dataset_id>/export")
@admin_required
def export_dataset(dataset_id: int):
    validate_csrf()
    dataset = db.get_or_404(Dataset, dataset_id)
    storage_root = Path(current_app.config["STORAGE_ROOT"])
    export_dir = storage_root / "exports" / dataset.code
    export_dir.mkdir(parents=True, exist_ok=True)
    archive_path = export_dir / f"{dataset.code}_accepted_export.zip"
    manifest_buffer = io.StringIO()
    writer = csv.writer(manifest_buffer)
    writer.writerow(
        [
            "dataset_code",
            "participant_code",
            "entity_id",
            "korean",
            "romanized",
            "selected_take",
            "filename",
            "duration_ms",
            "auto_flags",
        ]
    )
    exported = 0
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        sessions = RecordingSession.query.filter_by(dataset_id=dataset.id).all()
        for recording_session in sessions:
            for item in recording_session.session_prompts:
                if not item.accepted_take_id:
                    continue
                take = db.session.get(Take, item.accepted_take_id)
                if take is None:
                    continue
                relative_source = Path("processed") / take.processed_path if take.processed_path else Path("raw") / take.raw_path
                source = storage_root / relative_source
                if not source.exists():
                    continue
                suffix = source.suffix.lower()
                exported_name = f"{item.prompt.entity_id}_{recording_session.participant.code}{suffix}"
                archive.write(source, arcname=f"accepted_audio/{exported_name}")
                writer.writerow(
                    [
                        dataset.code,
                        recording_session.participant.code,
                        item.prompt.entity_id,
                        item.prompt.korean,
                        item.prompt.romanized,
                        take.take_number,
                        exported_name,
                        take.duration_ms or "",
                        take.auto_flags or "",
                    ]
                )
                exported += 1
        archive.writestr("manifest.csv", manifest_buffer.getvalue().encode("utf-8-sig"))
    if exported == 0:
        flash("accepted take가 없어 비어 있는 manifest만 포함된 export를 생성했습니다.", "warning")
    return send_file(archive_path, as_attachment=True, download_name=archive_path.name)
