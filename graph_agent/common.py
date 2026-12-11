"""Run artifacts and blind CSV input."""

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CSV_FIELDS = {"site": "사이트", "url": "검수 주소", "source": "원문"}


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def save(path, value):
    path.write_text(dump(value) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def read_targets(csv_path):
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        for field in CSV_FIELDS.values():
            if headers.count(field) != 1:
                raise ValueError(f"CSV에 '{field}' 열이 하나 있어야 합니다.")
        rows = [
            {key: (row[field] or "").strip() for key, field in CSV_FIELDS.items()}
            for row in reader
        ]
    if not rows:
        raise ValueError("CSV에 처리할 데이터 행이 없습니다.")
    return rows


def select(rows, site, source):
    rows = [row for row in rows if (row["site"], row["source"]) == (site, source)]
    if len(rows) != 1:
        raise ValueError(f"Expected one CSV row for {(site, source)}, found {len(rows)}")
    return rows[0]
