"""Export cycle data to JSON / CSV for backup or migration."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from enum import Enum
from typing import Any

from mcc.database.repository import CycleRepository


class ExportFormat(str, Enum):
    JSON = "json"
    CSV = "csv"


class DataExportService:
    """Export user or all-user cycle records."""

    VERSION = "2.0.0"

    def __init__(self, repo: CycleRepository) -> None:
        self.repo = repo

    async def export_user(
        self,
        user_id: str,
        fmt: ExportFormat = ExportFormat.JSON,
    ) -> str:
        payload = await self._build_user_payload(user_id)
        if fmt == ExportFormat.CSV:
            return self._to_csv(payload)
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    async def export_user_compact(self, user_id: str) -> str:
        payload = await self._build_user_payload(user_id)
        return self._to_compact_text(payload)

    @staticmethod
    def _to_compact_text(payload: dict[str, Any]) -> str:
        lines = ["[periods]"]
        for period in payload.get("periods", []):
            end = period.get("end_date") or ""
            lines.append(f"{period.get('start_date')},{end}".rstrip(","))
        lines.append("[daily]")
        for daily in payload.get("daily_status", []):
            lines.append(
                ",".join(
                    [
                        str(daily.get("date") or ""),
                        str(daily.get("flow") or ""),
                        str(daily.get("pain_level") if daily.get("pain_level") is not None else ""),
                        str(daily.get("medication") or ""),
                        str(daily.get("notes") or ""),
                    ]
                ).rstrip(",")
            )
        return "\n".join(lines)

    @staticmethod
    def split_for_chat(text: str, chunk_size: int = 3500) -> list[str]:
        if len(text) <= chunk_size:
            return [text]
        chunks: list[str] = []
        start = 0
        while start < len(text):
            chunks.append(text[start : start + chunk_size])
            start += chunk_size
        return chunks

    async def export_all(self, fmt: ExportFormat = ExportFormat.JSON) -> str:
        user_ids = await self.repo.list_user_ids()
        payload = {
            "export_version": self.VERSION,
            "exported_at": datetime.now().isoformat(),
            "user_count": len(user_ids),
            "users": [],
        }
        for uid in user_ids:
            payload["users"].append(await self._build_user_payload(uid))
        if fmt == ExportFormat.CSV:
            return self._to_csv_all(payload["users"])
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    async def _build_user_payload(self, user_id: str) -> dict[str, Any]:
        periods = await self.repo.get_periods(user_id, limit=999)
        daily = await self.repo.get_all_daily_status(user_id)
        prefs = await self.repo.get_preferences(user_id)
        return {
            "user_id": user_id,
            "exported_at": datetime.now().isoformat(),
            "periods": [
                {
                    "id": p.id,
                    "start_date": p.start_date.isoformat(),
                    "end_date": p.end_date.isoformat() if p.end_date else None,
                }
                for p in periods
            ],
            "daily_status": [
                {
                    "date": d.record_date.isoformat(),
                    "flow": d.flow,
                    "pain_level": d.pain_level,
                    "medication": d.medication,
                    "mood": d.mood,
                    "notes": d.notes,
                }
                for d in daily
            ],
            "preferences": {
                "medical_advice_veto": prefs.medical_advice_veto,
                "veto_until": prefs.veto_until.isoformat() if prefs.veto_until else None,
                "nsfw_lock_override": prefs.nsfw_lock_override,
            },
        }

    def _to_csv(self, payload: dict[str, Any]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["# MCC Export", payload.get("user_id", "")])
        writer.writerow([])
        writer.writerow(["## periods"])
        writer.writerow(["start_date", "end_date"])
        for p in payload.get("periods", []):
            writer.writerow([p.get("start_date"), p.get("end_date")])
        writer.writerow([])
        writer.writerow(["## daily_status"])
        writer.writerow(["date", "flow", "pain_level", "medication", "mood", "notes"])
        for d in payload.get("daily_status", []):
            writer.writerow([
                d.get("date"), d.get("flow"), d.get("pain_level"),
                d.get("medication"), d.get("mood"), d.get("notes"),
            ])
        return buf.getvalue()

    def _to_csv_all(self, users: list[dict[str, Any]]) -> str:
        parts = [self._to_csv(u) for u in users]
        return "\n---\n".join(parts)

    async def save_export(
        self,
        content: str,
        export_dir: str,
        filename: str,
    ) -> str:
        import os

        os.makedirs(export_dir, exist_ok=True)
        path = os.path.join(export_dir, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path
