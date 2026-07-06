"""Cycle phase calculation and anomaly detection."""

from __future__ import annotations

import statistics
from datetime import date, timedelta
from typing import Optional

from mcc.database.models import CyclePhase, CycleSnapshot, PeriodRecord


class CycleCalculator:
    """Compute cycle phases, variance, and PMS windows from period history."""

    DEFAULT_CYCLE_LENGTH = 28
    DEFAULT_PERIOD_LENGTH = 5

    def __init__(self, pms_days_before: int = 4, variance_threshold: float = 7.0) -> None:
        self.pms_days_before = pms_days_before
        self.variance_threshold = variance_threshold

    def compute_snapshot(
        self,
        periods: list[PeriodRecord],
        today: date | None = None,
    ) -> CycleSnapshot:
        today = today or date.today()
        active = next((p for p in periods if p.end_date is None), None)
        is_on_period = active is not None

        completed = [p for p in periods if p.end_date is not None]
        cycle_lengths = self._cycle_lengths(completed)
        avg_length = statistics.mean(cycle_lengths) if cycle_lengths else None
        variance = statistics.stdev(cycle_lengths) if len(cycle_lengths) >= 2 else None
        anomaly = variance is not None and variance >= self.variance_threshold

        last_start = self._last_period_start(periods)
        day_in_cycle: Optional[int] = None
        days_until: Optional[int] = None
        phase = CyclePhase.UNKNOWN

        if is_on_period and active:
            day_in_cycle = (today - active.start_date).days + 1
            phase = CyclePhase.MENSTRUAL
        elif last_start and avg_length:
            day_in_cycle = (today - last_start).days + 1
            days_until = max(0, int(round(avg_length)) - day_in_cycle + 1)
            phase = self._resolve_phase(day_in_cycle, int(round(avg_length)), days_until)

        is_pms = (
            days_until is not None
            and 0 < days_until <= self.pms_days_before
            and not is_on_period
        )
        if is_pms:
            phase = CyclePhase.PMS

        return CycleSnapshot(
            phase=phase,
            day_in_cycle=day_in_cycle,
            days_until_period=days_until,
            cycle_length_avg=avg_length,
            cycle_variance=variance,
            is_on_period=is_on_period,
            is_pms_window=is_pms,
            anomaly_detected=anomaly,
        )

    def _resolve_phase(
        self, day_in_cycle: int, avg_length: int, days_until: int
    ) -> CyclePhase:
        if days_until <= self.pms_days_before:
            return CyclePhase.PMS
        ovulation_day = max(12, avg_length - 14)
        if day_in_cycle <= self.DEFAULT_PERIOD_LENGTH:
            return CyclePhase.MENSTRUAL
        if day_in_cycle < ovulation_day - 2:
            return CyclePhase.FOLLICULAR
        if abs(day_in_cycle - ovulation_day) <= 2:
            return CyclePhase.OVULATION
        return CyclePhase.LUTEAL

    @staticmethod
    def _cycle_lengths(periods: list[PeriodRecord]) -> list[int]:
        sorted_periods = sorted(periods, key=lambda p: p.start_date)
        lengths: list[int] = []
        for i in range(1, len(sorted_periods)):
            delta = (sorted_periods[i].start_date - sorted_periods[i - 1].start_date).days
            if 15 <= delta <= 45:
                lengths.append(delta)
        return lengths

    @staticmethod
    def _last_period_start(periods: list[PeriodRecord]) -> Optional[date]:
        if not periods:
            return None
        return max(p.start_date for p in periods)

    def calendar_markers(
        self, periods: list[PeriodRecord], year: int, month: int
    ) -> dict[str, str]:
        """Return date -> marker type for calendar UI."""
        from calendar import monthrange

        _, last_day = monthrange(year, month)
        start = date(year, month, 1)
        end = date(year, month, last_day)
        markers: dict[str, str] = {}

        for period in periods:
            p_end = period.end_date or period.start_date + timedelta(days=self.DEFAULT_PERIOD_LENGTH - 1)
            current = max(period.start_date, start)
            while current <= min(p_end, end):
                markers[current.isoformat()] = "period"
                current += timedelta(days=1)

        snapshot = self.compute_snapshot(periods)
        if snapshot.days_until_period and snapshot.cycle_length_avg:
            predicted_start = date.today() + timedelta(days=snapshot.days_until_period)
            for d in range(5):
                mark = predicted_start + timedelta(days=d)
                if start <= mark <= end:
                    key = mark.isoformat()
                    if key not in markers:
                        markers[key] = "predicted"

        return markers
