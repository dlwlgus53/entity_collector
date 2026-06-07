from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from .models import RecordingSession, SessionPrompt

MIME_EXTENSIONS = {
    "audio/webm": ".webm",
    "audio/webm;codecs=opus": ".webm",
    "audio/ogg": ".ogg",
    "audio/ogg;codecs=opus": ".ogg",
    "audio/mp4": ".m4a",
    "audio/mp4;codecs=mp4a.40.2": ".m4a",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}
ALLOWED_RAW_EXTENSIONS = {".webm", ".ogg", ".m4a", ".mp4", ".wav"}


def safe_component(value: str) -> str:
    cleaned = secure_filename(value)
    return cleaned or "unknown"


def extension_for_upload(audio_file: FileStorage, mime_type: str) -> str:
    normalized = (mime_type or audio_file.mimetype or "").lower()
    extension = MIME_EXTENSIONS.get(normalized)
    if extension:
        return extension
    suffix = Path(secure_filename(audio_file.filename or "")).suffix.lower()
    if suffix in ALLOWED_RAW_EXTENSIONS:
        return suffix
    return ".webm"


def relative_paths(
    recording_session: RecordingSession, session_prompt: SessionPrompt, take_number: int, extension: str
) -> tuple[Path, Path]:
    dataset_code = safe_component(recording_session.dataset.code)
    participant_code = safe_component(recording_session.participant.code)
    entity_id = safe_component(session_prompt.prompt.entity_id)
    stem = f"{entity_id}_{participant_code}_take{take_number:02d}"
    directory = Path(dataset_code) / participant_code / entity_id
    return directory / f"{stem}{extension}", directory / f"{stem}.wav"


def save_raw_file(audio_file: FileStorage, relative_raw_path: Path) -> int:
    storage_root = Path(current_app.config["STORAGE_ROOT"])
    destination = storage_root / "raw" / relative_raw_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    audio_file.save(temporary)
    temporary.replace(destination)
    return destination.stat().st_size


def transcode_to_wav(relative_raw_path: Path, relative_wav_path: Path) -> tuple[str | None, int | None]:
    if not current_app.config.get("PROCESS_AUDIO", True):
        return None, None
    if shutil.which("ffmpeg") is None:
        return None, None

    storage_root = Path(current_app.config["STORAGE_ROOT"])
    source = storage_root / "raw" / relative_raw_path
    destination = storage_root / "processed" / relative_wav_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(current_app.config["AUDIO_SAMPLE_RATE"]),
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    if result.returncode != 0 or not destination.exists():
        return None, None
    return str(relative_wav_path), probe_duration_ms(destination)


def probe_duration_ms(path: Path) -> int | None:
    if shutil.which("ffprobe") is None:
        return None
    command = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    if result.returncode != 0:
        return None
    try:
        seconds = float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return round(seconds * 1000)


def determine_flags(duration_ms: int | None, size_bytes: int, interrupted: bool) -> str | None:
    flags: list[str] = []
    if size_bytes == 0:
        flags.append("empty_file")
    if duration_ms is not None and duration_ms < int(current_app.config["MIN_DURATION_MS"]):
        flags.append("too_short")
    if duration_ms is not None and duration_ms > int(current_app.config["MAX_DURATION_MS"]):
        flags.append("too_long")
    if interrupted:
        flags.append("interrupted")
    return ",".join(flags) or None
