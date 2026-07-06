"""Database models and schema for menstrual cycle data."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Optional


class FlowLevel(str, Enum):
    LIGHT = "量少"
    NORMAL = "正常"
    HEAVY = "量多"


class CyclePhase(str, Enum):
    MENSTRUAL = "menstrual"
    FOLLICULAR = "follicular"
    OVULATION = "ovulation"
    LUTEAL = "luteal"
    PMS = "pms"
    UNKNOWN = "unknown"


@dataclass
class PeriodRecord:
    """A single menstrual period span."""

    id: Optional[int] = None
    user_id: str = ""
    start_date: date = field(default_factory=date.today)
    end_date: Optional[date] = None
    created_at: Optional[datetime] = None


@dataclass
class DailyStatus:
    """Daily body status entry."""

    id: Optional[int] = None
    user_id: str = ""
    record_date: date = field(default_factory=date.today)
    flow: Optional[str] = None
    pain_level: Optional[int] = None  # 0-10
    medication: Optional[str] = None
    mood: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class UserPreferences:
    """Per-user middleware preferences."""

    user_id: str = ""
    medical_advice_veto: bool = False
    veto_until: Optional[date] = None
    nsfw_lock_override: Optional[bool] = None  # None = use global config
    updated_at: Optional[datetime] = None


@dataclass
class CycleSnapshot:
    """Computed cycle state for prompt injection."""

    phase: CyclePhase
    day_in_cycle: Optional[int]
    days_until_period: Optional[int]
    cycle_length_avg: Optional[float]
    cycle_variance: Optional[float]
    is_on_period: bool
    is_pms_window: bool
    anomaly_detected: bool
