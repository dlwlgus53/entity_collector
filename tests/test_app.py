from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest

from asrcollector import create_app
from asrcollector.extensions import db
from asrcollector.models import Dataset, Prompt, RecordingSession, Take


@pytest.fixture()
def app(tmp_path: Path):
    database_path = tmp_path / "test.sqlite3"
    storage_path = tmp_path / "storage"
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "ADMIN_PASSWORD": "test-admin-password",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "STORAGE_ROOT": storage_path,
            "PROCESS_AUDIO": False,
            "PUBLIC_BASE_URL": "",
            "WTF_CSRF_ENABLED": False,
        }
    )
    with application.app_context():
        db.drop_all()
        db.create_all()
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_from(response) -> str:
    html = response.get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def login_admin(client):
    token = csrf_from(client.get("/admin/login"))
    response = client.post("/admin/login", data={"csrf_token": token, "password": "test-admin-password"})
    assert response.status_code == 302


def test_full_collection_and_export_flow(app, client):
    login_admin(client)
    token = csrf_from(client.get("/admin/datasets/new"))
    csv_bytes = b"entity_id,korean,romanized\nRD0001,\xea\xb2\xbd\xeb\xb3\xb5\xea\xb6\x81,Gyeongbokgung\nRD0002,\xec\xa0\x9c\xec\xa3\xbc\xeb\x8f\x84,Jejudo\n"
    response = client.post(
        "/admin/datasets/new",
        data={"csrf_token": token, "name": "Pilot", "code": "DS001", "csv_file": (io.BytesIO(csv_bytes), "prompts.csv")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "DS001" in response.get_data(as_text=True)

    with app.app_context():
        dataset_id = Dataset.query.filter_by(code="DS001").one().id

    token = csrf_from(client.get(f"/admin/datasets/{dataset_id}"))
    response = client.post(
        f"/admin/datasets/{dataset_id}/participants",
        data={"csrf_token": token, "participant_codes": "P001"},
    )
    body = response.get_data(as_text=True)
    match = re.search(r'value="(http://localhost/s/P001/[^\"]+)"', body)
    assert match
    invitation_path = match.group(1).replace("http://localhost", "")
    participant_base = invitation_path

    landing = client.get(participant_base)
    assert "participant P001" in landing.get_data(as_text=True)
    consent = client.post(f"{participant_base}/consent", data={"consent": "yes"})
    assert consent.status_code == 302

    api_base = participant_base.replace("/s/", "/api/s/")
    state = client.get(f"{api_base}/state").get_json()
    assert state["prompt"]["entity_id"] == "RD0001"
    first_prompt_id = state["prompt"]["session_prompt_id"]

    upload = client.post(
        f"{api_base}/takes",
        data={
            "session_prompt_id": str(first_prompt_id),
            "duration_ms": "840",
            "mime_type": "audio/webm",
            "audio": (io.BytesIO(b"fake-webm-content"), "recording.webm"),
        },
        content_type="multipart/form-data",
    )
    assert upload.status_code == 201
    first_take_id = upload.get_json()["take"]["id"]
    assert upload.get_json()["state"]["participant_selected_take_id"] == first_take_id

    next_state = client.post(f"{api_base}/navigate", json={"direction": "next"}).get_json()
    assert next_state["prompt"]["entity_id"] == "RD0002"

    second_prompt_id = next_state["prompt"]["session_prompt_id"]
    upload = client.post(
        f"{api_base}/takes",
        data={
            "session_prompt_id": str(second_prompt_id),
            "duration_ms": "910",
            "mime_type": "audio/webm",
            "audio": (io.BytesIO(b"second-fake-webm-content"), "recording.webm"),
        },
        content_type="multipart/form-data",
    )
    second_take_id = upload.get_json()["take"]["id"]
    complete = client.post(f"{api_base}/navigate", json={"direction": "next"}).get_json()
    assert complete["completed"] is True

    with app.app_context():
        session_id = RecordingSession.query.one().id
    review_page = client.get(f"/admin/sessions/{session_id}/review")
    review_csrf = csrf_from(review_page)
    client.post(
        f"/admin/takes/{first_take_id}/decision",
        data={"csrf_token": review_csrf, "decision": "accept", "review_note": "good"},
    )
    review_csrf = csrf_from(client.get(f"/admin/sessions/{session_id}/review"))
    client.post(
        f"/admin/takes/{second_take_id}/decision",
        data={"csrf_token": review_csrf, "decision": "accept", "review_note": "good"},
    )
    export_csrf = csrf_from(client.get(f"/admin/datasets/{dataset_id}"))
    exported = client.post(f"/admin/datasets/{dataset_id}/export", data={"csrf_token": export_csrf})
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.data)) as archive:
        names = archive.namelist()
        assert "manifest.csv" in names
        assert "accepted_audio/RD0001_P001.webm" in names
        assert "accepted_audio/RD0002_P001.webm" in names
        assert "Gyeongbokgung" in archive.read("manifest.csv").decode("utf-8-sig")

    with app.app_context():
        assert Take.query.count() == 2


def test_import_dataset_cli(app, tmp_path: Path):
    csv_path = tmp_path / "prompts.csv"
    csv_path.write_text(
        "entity_id,korean,romanized,category\n"
        "RD0001,경복궁,Gyeongbokgung,place\n"
        "RD0002,제주도,Jejudo,place\n",
        encoding="utf-8",
    )

    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["import-dataset", str(csv_path), "--code", "DS_PRELOAD", "--name", "Preloaded prompts"]
    )

    assert result.exit_code == 0
    assert "Imported dataset DS_PRELOAD with 2 prompts." in result.output
    with app.app_context():
        dataset = Dataset.query.filter_by(code="DS_PRELOAD").one()
        assert dataset.name == "Preloaded prompts"
        assert Prompt.query.filter_by(dataset_id=dataset.id).count() == 2


def test_ffmpeg_wav_standardization_when_available(tmp_path: Path):
    import shutil
    import wave

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg tools are not installed")

    from asrcollector.audio import transcode_to_wav

    storage_path = tmp_path / "storage"
    raw_dir = storage_path / "raw" / "test"
    raw_dir.mkdir(parents=True)
    input_path = raw_dir / "source.wav"
    with wave.open(str(input_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 8000)

    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'audio.sqlite3'}",
            "STORAGE_ROOT": storage_path,
            "PROCESS_AUDIO": True,
            "AUDIO_SAMPLE_RATE": 16000,
        }
    )
    with application.app_context():
        processed_path, duration_ms = transcode_to_wav(Path("test/source.wav"), Path("test/source.wav"))
    assert processed_path == "test/source.wav"
    assert duration_ms == 1000
    assert (storage_path / "processed" / "test" / "source.wav").exists()
