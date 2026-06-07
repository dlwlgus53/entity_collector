from __future__ import annotations

import csv
from collections.abc import Iterable

from .extensions import db
from .models import Dataset, Prompt
from .utils import normalize_code

REQUIRED_COLUMNS = {"entity_id", "korean", "romanized"}


def read_prompt_rows(csv_file) -> list[dict]:
    reader = csv.DictReader(csv_file)
    if not reader.fieldnames or not REQUIRED_COLUMNS.issubset(set(reader.fieldnames)):
        raise ValueError("CSV에는 entity_id, korean, romanized 컬럼이 필요합니다.")

    rows: list[dict] = []
    entity_ids: set[str] = set()
    for row_number, row in enumerate(reader, start=2):
        entity_id = normalize_code(row.get("entity_id", ""), field_name=f"row {row_number} entity_id")
        korean = (row.get("korean") or "").strip()
        romanized = (row.get("romanized") or "").strip()
        if not korean or not romanized:
            raise ValueError(f"{row_number}행의 korean 또는 romanized 값이 비어 있습니다.")
        if entity_id in entity_ids:
            raise ValueError(f"중복 entity_id: {entity_id}")
        entity_ids.add(entity_id)
        rows.append(
            {
                "entity_id": entity_id,
                "korean": korean,
                "romanized": romanized,
                "category": (row.get("category") or "").strip() or None,
            }
        )

    if not rows:
        raise ValueError("CSV에 데이터 행이 없습니다.")
    return rows


def create_dataset_from_rows(*, code: str, name: str, rows: Iterable[dict]) -> Dataset:
    if Dataset.query.filter_by(code=code).first():
        raise ValueError("이미 존재하는 데이터셋 코드입니다.")

    dataset = Dataset(code=code, name=name)
    db.session.add(dataset)
    db.session.flush()
    db.session.add_all(
        [
            Prompt(dataset_id=dataset.id, sequence=index, **row)
            for index, row in enumerate(rows, start=1)
        ]
    )
    return dataset
