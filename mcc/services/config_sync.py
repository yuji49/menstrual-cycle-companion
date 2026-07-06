"""Sync manual entries from plugin config panel into SQLite."""

from __future__ import annotations

from datetime import date
from typing import Any

from mcc.database.models import DailyStatus
from mcc.database.repository import CycleRepository


def _parse_date(value: str | None) -> date | None:
    if not value or not str(value).strip():
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _flatten_entry(entry: Any, field_keys: tuple[str, ...]) -> dict[str, Any]:
    """AstrBot template_list entries may be flat or nested under template name."""
    if not isinstance(entry, dict):
        return {}
    if any(k in entry for k in field_keys):
        return entry
    for value in entry.values():
        if isinstance(value, dict) and any(k in value for k in field_keys):
            return value
    return entry


class ConfigSyncService:
    """Write _conf_schema template_list entries into mcc.db on config save / reload."""

    def __init__(self, repo: CycleRepository) -> None:
        self.repo = repo

    async def sync_from_config(self, config: dict[str, Any]) -> dict[str, int]:
        user_id = str(config.get("record_user_id") or "default").strip() or "default"
        period_count = 0
        daily_count = 0

        for entry in config.get("manual_period_entries") or []:
            row = _flatten_entry(entry, ("start_date",))
            if not row:
                continue
            start = _parse_date(row.get("start_date"))
            if not start:
                continue
            end = _parse_date(row.get("end_date"))
            await self.repo.upsert_period_span(user_id, start, end)
            period_count += 1

        for entry in config.get("manual_daily_entries") or []:
            row = _flatten_entry(entry, ("record_date",))
            if not row:
                continue
            record_date = _parse_date(row.get("record_date"))
            if not record_date:
                continue
            pain = row.get("pain_level")
            status = DailyStatus(
                user_id=user_id,
                record_date=record_date,
                flow=row.get("flow") or None,
                pain_level=int(pain) if pain not in (None, "") else None,
                medication=row.get("medication") or None,
                notes=row.get("notes") or None,
            )
            await self.repo.upsert_daily_status(status)
            daily_count += 1

        return {"periods": period_count, "daily": daily_count}
