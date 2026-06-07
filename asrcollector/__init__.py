from __future__ import annotations

from pathlib import Path

import click
from flask import Flask, jsonify, render_template
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config
from .datasets import create_dataset_from_rows, read_prompt_rows
from .extensions import db
from .utils import csrf_token, is_admin, normalize_code


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    storage_root = Path(app.config["STORAGE_ROOT"])
    for directory in ("raw", "processed", "exports"):
        (storage_root / directory).mkdir(parents=True, exist_ok=True)

    if app.config.get("TRUST_PROXY_HEADERS"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)

    from .admin import admin_bp
    from .api import api_bp
    from .participant import participant_bp

    app.register_blueprint(admin_bp)
    app.register_blueprint(participant_bp)
    app.register_blueprint(api_bp)

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["is_admin"] = is_admin

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response

    @app.errorhandler(413)
    def file_too_large(_error):
        return jsonify({"error": "Uploaded file is too large."}), 413

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", message="The requested page was not found."), 404

    @app.cli.command("init-db")
    def init_db_command() -> None:
        db.create_all()
        click.echo("Database initialized.")

    @app.cli.command("import-dataset")
    @click.argument("csv_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--code", required=True, help="Dataset code, for example DS001.")
    @click.option("--name", required=True, help="Dataset display name.")
    def import_dataset_command(csv_path: Path, code: str, name: str) -> None:
        """Import a prompt CSV into the database before running the server."""
        try:
            normalized_code = normalize_code(code, field_name="dataset code")
            normalized_name = name.strip()
            if not normalized_name:
                raise ValueError("데이터셋 이름을 입력하세요.")
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = read_prompt_rows(handle)
            create_dataset_from_rows(code=normalized_code, name=normalized_name, rows=rows)
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Imported dataset {normalized_code} with {len(rows)} prompts.")

    with app.app_context():
        db.create_all()

    return app
