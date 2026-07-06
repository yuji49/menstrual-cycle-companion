"""Dashboard API for WebUI / standalone frontend integration."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from typing import Any, Callable, Awaitable

from mcc.database.models import DailyStatus, PeriodRecord
from mcc.database.repository import CycleRepository
from mcc.services.cycle_calculator import CycleCalculator


class DashboardAPI:
    """Lightweight JSON API surface for calendar WebUI."""

    def __init__(self, repo: CycleRepository, calculator: CycleCalculator) -> None:
        self.repo = repo
        self.calculator = calculator

    async def get_overview(self, user_id: str) -> dict[str, Any]:
        periods = await self.repo.get_periods(user_id)
        snapshot = self.calculator.compute_snapshot(periods)
        prefs = await self.repo.get_preferences(user_id)
        active = await self.repo.get_active_period(user_id)
        return {
            "snapshot": {
                "phase": snapshot.phase.value,
                "day_in_cycle": snapshot.day_in_cycle,
                "days_until_period": snapshot.days_until_period,
                "cycle_length_avg": snapshot.cycle_length_avg,
                "cycle_variance": snapshot.cycle_variance,
                "is_on_period": snapshot.is_on_period,
                "is_pms_window": snapshot.is_pms_window,
                "anomaly_detected": snapshot.anomaly_detected,
            },
            "active_period": self._period_dict(active) if active else None,
            "preferences": {
                "medical_advice_veto": prefs.medical_advice_veto,
                "veto_until": prefs.veto_until.isoformat() if prefs.veto_until else None,
                "nsfw_lock_override": prefs.nsfw_lock_override,
            },
        }

    async def get_calendar(self, user_id: str, year: int, month: int) -> dict[str, Any]:
        periods = await self.repo.get_periods(user_id, limit=24)
        markers = self.calculator.calendar_markers(periods, year, month)
        from calendar import monthrange

        _, last_day = monthrange(year, month)
        start = date(year, month, 1)
        end = date(year, month, last_day)
        daily = await self.repo.get_daily_status_range(user_id, start, end)
        status_map = {d.record_date.isoformat(): self._status_dict(d) for d in daily}
        return {
            "year": year,
            "month": month,
            "markers": markers,
            "daily_status": status_map,
        }

    async def update_period(
        self,
        user_id: str,
        action: str,
        target_date: date | None = None,
    ) -> dict[str, Any]:
        target_date = target_date or date.today()
        if action == "start":
            record = await self.repo.start_period(user_id, target_date)
        elif action == "end":
            record = await self.repo.end_period(user_id, target_date)
            if not record:
                return {"ok": False, "error": "no_active_period"}
        else:
            return {"ok": False, "error": "invalid_action"}
        return {"ok": True, "period": self._period_dict(record)}

    async def update_daily_status(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        record_date = date.fromisoformat(payload.get("date", date.today().isoformat()))
        status = DailyStatus(
            user_id=user_id,
            record_date=record_date,
            flow=payload.get("flow"),
            pain_level=payload.get("pain_level"),
            medication=payload.get("medication"),
            mood=payload.get("mood"),
            notes=payload.get("notes"),
        )
        await self.repo.upsert_daily_status(status)
        return {"ok": True, "status": self._status_dict(status)}

    async def update_preferences(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        prefs = await self.repo.get_preferences(user_id)
        if "medical_advice_veto" in payload:
            prefs.medical_advice_veto = bool(payload["medical_advice_veto"])
        if "veto_until" in payload and payload["veto_until"]:
            prefs.veto_until = date.fromisoformat(payload["veto_until"])
        if "nsfw_lock_override" in payload:
            val = payload["nsfw_lock_override"]
            prefs.nsfw_lock_override = bool(val) if val is not None else None
        await self.repo.save_preferences(prefs)
        return {"ok": True}

    @staticmethod
    def _period_dict(p: PeriodRecord) -> dict[str, Any]:
        return {
            "id": p.id,
            "start_date": p.start_date.isoformat(),
            "end_date": p.end_date.isoformat() if p.end_date else None,
        }

    @staticmethod
    def _status_dict(s: DailyStatus) -> dict[str, Any]:
        return {
            "date": s.record_date.isoformat(),
            "flow": s.flow,
            "pain_level": s.pain_level,
            "medication": s.medication,
            "mood": s.mood,
            "notes": s.notes,
        }


def serialize(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
