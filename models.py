"""Audit models and append-only JSON persistence for the HITL workflow."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_AUDIT_PATH = PROJECT_DIR / "audit_log.json"
_AUDIT_LOCK = threading.Lock()


class AuditEntry(BaseModel):
    """One agent/human decision recorded in the audit trail."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    agent_id: str = Field(min_length=1)
    action: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    reviewer_id: str = Field(min_length=1)
    decision: Literal["auto_execute", "approve", "reject", "edit"]


def load_audit_log(path: str | Path = DEFAULT_AUDIT_PATH) -> list[dict]:
    """Load audit history; a missing or empty file represents an empty history."""

    audit_path = Path(path)
    if not audit_path.exists() or audit_path.stat().st_size == 0:
        return []

    with audit_path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError("audit_log.json must contain a JSON array")
    return data


def append_audit_entry(
    entry: AuditEntry, path: str | Path = DEFAULT_AUDIT_PATH
) -> None:
    """Append an entry while preserving all previous audit records."""

    audit_path = Path(path)
    audit_path.parent.mkdir(parents=True, exist_ok=True)

    with _AUDIT_LOCK:
        history = load_audit_log(audit_path)
        history.append(entry.model_dump(mode="json"))

        temporary_path = audit_path.with_suffix(audit_path.suffix + ".tmp")
        with temporary_path.open("w", encoding="utf-8") as file:
            json.dump(history, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary_path, audit_path)

