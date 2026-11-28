"""JSON file stores for the mock mailbox and calendar.

Stores live under data/: inbox, calendar, outbox, trash, quarantine,
followups, alerts. Each store is a JSON list of records. There is deliberately
NO network code here: the "mailbox" is a folder of files, and "sending" a
reply means appending a record to outbox.json. There is no SMTP code path
anywhere in this project.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

STORE_NAMES = ("inbox", "calendar", "outbox", "trash", "quarantine", "followups", "alerts")


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, name: str) -> Path:
        if name not in STORE_NAMES:
            raise ValueError(f"unknown store: {name}")
        return self.data_dir / f"{name}.json"

    def load(self, name: str) -> list[dict[str, Any]]:
        path = self._path(name)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        return data if isinstance(data, list) else []

    def save(self, name: str, records: list[dict[str, Any]]) -> None:
        path = self._path(name)
        tmp = path.with_suffix(".json.tmp")
        with self._lock:
            tmp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)

    def append(self, name: str, record: dict[str, Any]) -> dict[str, Any]:
        records = self.load(name)
        records.append(record)
        self.save(name, records)
        return record

    def remove(self, name: str, record_id: str) -> dict[str, Any] | None:
        records = self.load(name)
        kept, removed = [], None
        for rec in records:
            if rec.get("id") == record_id and removed is None:
                removed = rec
            else:
                kept.append(rec)
        if removed is not None:
            self.save(name, kept)
        return removed

    def get(self, name: str, record_id: str) -> dict[str, Any] | None:
        for rec in self.load(name):
            if rec.get("id") == record_id:
                return rec
        return None

    def reset_all(self) -> None:
        for name in STORE_NAMES:
            self.save(name, [])
