"""Import cycle data from JSON export or compact text backup."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from mcc.database.models import DailyStatus
from mcc.database.repository import CycleRepository


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = text[:10].replace(".", "-").replace("/", "-")
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


class DataImportService:
    """Merge-import periods and daily status (upsert by date, safe to run repeatedly)."""

    SUPPORTED_VERSIONS = {"2.0.0", "2.0.0+"}

    def __init__(self, repo: CycleRepository) -> None:
        self.repo = repo

    async def import_json(
        self,
        raw: str,
        target_user_id: str,
        *,
        import_preferences: bool = True,
    ) -> dict[str, Any]:
        raw = raw.strip()
        if not raw:
            return {"periods": 0, "daily": 0, "errors": ["导入内容为空"]}

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            return {"periods": 0, "daily": 0, "errors": [f"JSON 格式错误：{e}"]}

        payloads = self._normalize_payloads(data, target_user_id)
        if not payloads:
            return {"periods": 0, "daily": 0, "errors": ["未找到可导入的 periods / daily_status 数据"]}

        total: dict[str, Any] = {"periods": 0, "daily": 0, "errors": []}
        for payload in payloads:
            uid = str(payload.get("user_id") or target_user_id)
            if uid != target_user_id and len(payloads) > 1:
                continue
            if uid != target_user_id and len(payloads) == 1:
                uid = target_user_id

            p_count, p_errs = await self._import_periods(uid, payload.get("periods") or [])
            d_count, d_errs = await self._import_daily(uid, payload.get("daily_status") or [])
            total["periods"] += p_count
            total["daily"] += d_count
            total["errors"].extend(p_errs)
            total["errors"].extend(d_errs)

            if import_preferences and payload.get("preferences"):
                await self._import_preferences(uid, payload["preferences"])

        return total

    async def import_compact_text(
        self,
        raw: str,
        target_user_id: str,
    ) -> dict[str, Any]:
        """Optional compact format — periods and daily blocks separated by headers."""
        raw = raw.strip()
        if not raw:
            return {"periods": 0, "daily": 0, "errors": ["导入内容为空"]}

        period_lines: list[str] = []
        daily_lines: list[str] = []
        section = "periods"
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            lower = line.lower()
            if lower in ("[periods]", "[经期]", "## periods"):
                section = "periods"
                continue
            if lower in ("[daily]", "[每日]", "## daily_status", "[daily_status]"):
                section = "daily"
                continue
            if section == "periods":
                period_lines.append(line)
            else:
                daily_lines.append(line)

        if not period_lines and not daily_lines:
            return await self.import_json(raw, target_user_id)

        errors: list[str] = []
        period_count = 0
        for line in period_lines:
            parts = re.split(r"[,，\t|]", line)
            if len(parts) < 1:
                continue
            start = _parse_date(parts[0])
            if not start:
                errors.append(f"经期行日期无效：{line}")
                continue
            end = _parse_date(parts[1]) if len(parts) > 1 else None
            await self.repo.upsert_period_span(target_user_id, start, end)
            period_count += 1

        daily_count = 0
        for line in daily_lines:
            parts = re.split(r"[,，\t|]", line)
            if not parts:
                continue
            record_date = _parse_date(parts[0])
            if not record_date:
                errors.append(f"每日状态行日期无效：{line}")
                continue
            pain = None
            if len(parts) > 2 and str(parts[2]).strip().isdigit():
                pain = int(parts[2])
            status = DailyStatus(
                user_id=target_user_id,
                record_date=record_date,
                flow=parts[1].strip() or None if len(parts) > 1 else None,
                pain_level=pain,
                medication=parts[3].strip() or None if len(parts) > 3 else None,
                notes=parts[4].strip() or None if len(parts) > 4 else None,
            )
            await self.repo.upsert_daily_status(status)
            daily_count += 1

        return {"periods": period_count, "daily": daily_count, "errors": errors}

    async def import_from_file(self, path: str, target_user_id: str) -> dict[str, Any]:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        if path.lower().endswith(".json"):
            return await self.import_json(raw, target_user_id)
        return await self.import_compact_text(raw, target_user_id)

    def _normalize_payloads(
        self,
        data: dict[str, Any] | list[Any],
        target_user_id: str,
    ) -> list[dict[str, Any]]:
        if isinstance(data, list):
            return [p for p in data if isinstance(p, dict)]

        if "users" in data and isinstance(data["users"], list):
            matched = [
                u for u in data["users"]
                if isinstance(u, dict) and str(u.get("user_id", "")) == target_user_id
            ]
            if matched:
                return matched
            if len(data["users"]) == 1 and isinstance(data["users"][0], dict):
                return [data["users"][0]]
            return []

        if "periods" in data or "daily_status" in data:
            return [data]

        return []

    async def _import_periods(
        self,
        user_id: str,
        periods: list[Any],
    ) -> tuple[int, list[str]]:
        count = 0
        errors: list[str] = []
        for item in periods:
            if not isinstance(item, dict):
                continue
            start = _parse_date(item.get("start_date"))
            if not start:
                errors.append(f"跳过无效经期：{item}")
                continue
            end = _parse_date(item.get("end_date"))
            await self.repo.upsert_period_span(user_id, start, end)
            count += 1
        return count, errors

    async def _import_daily(
        self,
        user_id: str,
        daily: list[Any],
    ) -> tuple[int, list[str]]:
        count = 0
        errors: list[str] = []
        for item in daily:
            if not isinstance(item, dict):
                continue
            record_date = _parse_date(item.get("date") or item.get("record_date"))
            if not record_date:
                errors.append(f"跳过无效每日状态：{item}")
                continue
            pain = item.get("pain_level")
            status = DailyStatus(
                user_id=user_id,
                record_date=record_date,
                flow=item.get("flow") or None,
                pain_level=int(pain) if pain not in (None, "") else None,
                medication=item.get("medication") or None,
                mood=item.get("mood") or None,
                notes=item.get("notes") or None,
            )
            await self.repo.upsert_daily_status(status)
            count += 1
        return count, errors

    async def _import_preferences(self, user_id: str, prefs: dict[str, Any]) -> None:
        current = await self.repo.get_preferences(user_id)
        if "medical_advice_veto" in prefs:
            current.medical_advice_veto = bool(prefs["medical_advice_veto"])
        if prefs.get("veto_until"):
            parsed = _parse_date(prefs["veto_until"])
            if parsed:
                current.veto_until = parsed
        if "nsfw_lock_override" in prefs and prefs["nsfw_lock_override"] is not None:
            current.nsfw_lock_override = bool(prefs["nsfw_lock_override"])
        await self.repo.save_preferences(current)

    def find_latest_export(self, export_dir: str, user_id: str) -> str | None:
        import os

        if not os.path.isdir(export_dir):
            return None
        safe_id = user_id.replace(":", "_").replace("/", "_")[:32]
        prefix = f"mcc_export_{safe_id}_"
        candidates = [
            os.path.join(export_dir, name)
            for name in os.listdir(export_dir)
            if name.startswith(prefix) and name.endswith(".json")
        ]
        if not candidates:
            return None
        return max(candidates, key=os.path.getmtime)
