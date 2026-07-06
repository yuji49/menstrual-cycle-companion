"""SQLite persistence layer for cycle data."""

from __future__ import annotations

import os
from datetime import date, datetime
from typing import Optional

import aiosqlite

from mcc.database.models import DailyStatus, PeriodRecord, UserPreferences


SCHEMA = """
CREATE TABLE IF NOT EXISTS period_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS daily_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    record_date TEXT NOT NULL,
    flow TEXT,
    pain_level INTEGER,
    medication TEXT,
    mood TEXT,
    notes TEXT,
    UNIQUE(user_id, record_date)
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id TEXT PRIMARY KEY,
    medical_advice_veto INTEGER NOT NULL DEFAULT 0,
    veto_until TEXT,
    nsfw_lock_override INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_period_user ON period_records(user_id);
CREATE INDEX IF NOT EXISTS idx_daily_user_date ON daily_status(user_id, record_date);
"""


class CycleRepository:
    """Async SQLite repository for menstrual cycle data."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA)
            await db.commit()

    async def start_period(self, user_id: str, start: date | None = None) -> PeriodRecord:
        start = start or date.today()
        async with aiosqlite.connect(self.db_path) as db:
            active = await self._get_active_period(db, user_id)
            if active:
                return active
            cursor = await db.execute(
                "INSERT INTO period_records (user_id, start_date) VALUES (?, ?)",
                (user_id, start.isoformat()),
            )
            await db.commit()
            return PeriodRecord(
                id=cursor.lastrowid,
                user_id=user_id,
                start_date=start,
            )

    async def end_period(self, user_id: str, end: date | None = None) -> Optional[PeriodRecord]:
        end = end or date.today()
        async with aiosqlite.connect(self.db_path) as db:
            active = await self._get_active_period(db, user_id)
            if not active or not active.id:
                return None
            await db.execute(
                "UPDATE period_records SET end_date = ? WHERE id = ?",
                (end.isoformat(), active.id),
            )
            await db.commit()
            active.end_date = end
            return active

    async def get_periods(self, user_id: str, limit: int = 12) -> list[PeriodRecord]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT id, user_id, start_date, end_date, created_at
                FROM period_records
                WHERE user_id = ?
                ORDER BY start_date DESC
                LIMIT ?
                """,
                (user_id, limit),
            )
            rows = await cursor.fetchall()
            return [self._row_to_period(r) for r in rows]

    async def get_active_period(self, user_id: str) -> Optional[PeriodRecord]:
        async with aiosqlite.connect(self.db_path) as db:
            return await self._get_active_period(db, user_id)

    async def upsert_daily_status(self, status: DailyStatus) -> DailyStatus:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO daily_status (user_id, record_date, flow, pain_level, medication, mood, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, record_date) DO UPDATE SET
                    flow = excluded.flow,
                    pain_level = excluded.pain_level,
                    medication = excluded.medication,
                    mood = excluded.mood,
                    notes = excluded.notes
                """,
                (
                    status.user_id,
                    status.record_date.isoformat(),
                    status.flow,
                    status.pain_level,
                    status.medication,
                    status.mood,
                    status.notes,
                ),
            )
            await db.commit()
            return status

    async def get_daily_status(
        self, user_id: str, record_date: date
    ) -> Optional[DailyStatus]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM daily_status WHERE user_id = ? AND record_date = ?",
                (user_id, record_date.isoformat()),
            )
            row = await cursor.fetchone()
            return self._row_to_daily(row) if row else None

    async def get_daily_status_range(
        self, user_id: str, start: date, end: date
    ) -> list[DailyStatus]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT * FROM daily_status
                WHERE user_id = ? AND record_date BETWEEN ? AND ?
                ORDER BY record_date
                """,
                (user_id, start.isoformat(), end.isoformat()),
            )
            rows = await cursor.fetchall()
            return [self._row_to_daily(r) for r in rows]

    async def get_preferences(self, user_id: str) -> UserPreferences:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM user_preferences WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
            if not row:
                return UserPreferences(user_id=user_id)
            return UserPreferences(
                user_id=row["user_id"],
                medical_advice_veto=bool(row["medical_advice_veto"]),
                veto_until=date.fromisoformat(row["veto_until"]) if row["veto_until"] else None,
                nsfw_lock_override=(
                    bool(row["nsfw_lock_override"])
                    if row["nsfw_lock_override"] is not None
                    else None
                ),
                updated_at=datetime.fromisoformat(row["updated_at"]) if row["updated_at"] else None,
            )

    async def save_preferences(self, prefs: UserPreferences) -> UserPreferences:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO user_preferences (user_id, medical_advice_veto, veto_until, nsfw_lock_override, updated_at)
                VALUES (?, ?, ?, ?, datetime('now'))
                ON CONFLICT(user_id) DO UPDATE SET
                    medical_advice_veto = excluded.medical_advice_veto,
                    veto_until = excluded.veto_until,
                    nsfw_lock_override = excluded.nsfw_lock_override,
                    updated_at = datetime('now')
                """,
                (
                    prefs.user_id,
                    int(prefs.medical_advice_veto),
                    prefs.veto_until.isoformat() if prefs.veto_until else None,
                    (
                        int(prefs.nsfw_lock_override)
                        if prefs.nsfw_lock_override is not None
                        else None
                    ),
                ),
            )
            await db.commit()
            return prefs

    async def set_medical_veto(self, user_id: str, active: bool, until: date | None = None) -> None:
        prefs = await self.get_preferences(user_id)
        prefs.medical_advice_veto = active
        prefs.veto_until = until
        await self.save_preferences(prefs)

    async def upsert_period_span(
        self,
        user_id: str,
        start: date,
        end: date | None = None,
    ) -> None:
        """Upsert a period by start_date (for config panel manual entry)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id FROM period_records WHERE user_id = ? AND start_date = ?",
                (user_id, start.isoformat()),
            )
            row = await cursor.fetchone()
            end_str = end.isoformat() if end else None
            if row:
                await db.execute(
                    "UPDATE period_records SET end_date = ? WHERE id = ?",
                    (end_str, row["id"]),
                )
            else:
                await db.execute(
                    "INSERT INTO period_records (user_id, start_date, end_date) VALUES (?, ?, ?)",
                    (user_id, start.isoformat(), end_str),
                )
            await db.commit()

    async def update_period_record(
        self,
        user_id: str,
        match_start: date,
        *,
        new_start: date | None = None,
        end: date | None = None,
        clear_end: bool = False,
    ) -> bool:
        """Force overwrite a period row matched by start_date."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id FROM period_records WHERE user_id = ? AND start_date = ?",
                (user_id, match_start.isoformat()),
            )
            row = await cursor.fetchone()
            if not row:
                return False
            period_id = row["id"]
            if new_start is not None:
                await db.execute(
                    "UPDATE period_records SET start_date = ? WHERE id = ?",
                    (new_start.isoformat(), period_id),
                )
            if clear_end:
                await db.execute(
                    "UPDATE period_records SET end_date = NULL WHERE id = ?",
                    (period_id,),
                )
            elif end is not None:
                await db.execute(
                    "UPDATE period_records SET end_date = ? WHERE id = ?",
                    (end.isoformat(), period_id),
                )
            await db.commit()
            return True

    async def update_active_period(
        self,
        user_id: str,
        *,
        start: date | None = None,
        end: date | None = None,
        clear_end: bool = False,
    ) -> Optional[PeriodRecord]:
        """Update the ongoing period (no end_date), or the most recent record if none active."""
        record = await self.get_active_period(user_id)
        if not record:
            periods = await self.get_periods(user_id, limit=1)
            record = periods[0] if periods else None
        if not record or not record.id:
            return None

        if start is not None:
            await self.update_period_record(
                user_id, record.start_date, new_start=start
            )
            record.start_date = start
        if clear_end:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "UPDATE period_records SET end_date = NULL WHERE id = ?",
                    (record.id,),
                )
                await db.commit()
            record.end_date = None
        elif end is not None:
            async with aiosqlite.connect(self.db_path) as db:
                await db.execute(
                    "UPDATE period_records SET end_date = ? WHERE id = ?",
                    (end.isoformat(), record.id),
                )
                await db.commit()
            record.end_date = end
        return record

    async def delete_period_by_start(self, user_id: str, start: date) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "DELETE FROM period_records WHERE user_id = ? AND start_date = ?",
                (user_id, start.isoformat()),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def list_user_ids(self) -> list[str]:
        """Collect distinct user IDs from all tables (for multi-user export)."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """
                SELECT DISTINCT user_id FROM (
                    SELECT user_id FROM period_records
                    UNION SELECT user_id FROM daily_status
                    UNION SELECT user_id FROM user_preferences
                )
                ORDER BY user_id
                """
            )
            rows = await cursor.fetchall()
            return [r[0] for r in rows]

    async def get_all_daily_status(self, user_id: str) -> list[DailyStatus]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT * FROM daily_status
                WHERE user_id = ?
                ORDER BY record_date
                """,
                (user_id,),
            )
            rows = await cursor.fetchall()
            return [self._row_to_daily(r) for r in rows]

    async def _get_active_period(
        self, db: aiosqlite.Connection, user_id: str
    ) -> Optional[PeriodRecord]:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT id, user_id, start_date, end_date, created_at
            FROM period_records
            WHERE user_id = ? AND end_date IS NULL
            ORDER BY start_date DESC
            LIMIT 1
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
        return self._row_to_period(row) if row else None

    @staticmethod
    def _row_to_period(row: aiosqlite.Row) -> PeriodRecord:
        return PeriodRecord(
            id=row["id"],
            user_id=row["user_id"],
            start_date=date.fromisoformat(row["start_date"]),
            end_date=date.fromisoformat(row["end_date"]) if row["end_date"] else None,
            created_at=datetime.fromisoformat(row["created_at"]) if row["created_at"] else None,
        )

    @staticmethod
    def _row_to_daily(row: aiosqlite.Row) -> DailyStatus:
        return DailyStatus(
            id=row["id"],
            user_id=row["user_id"],
            record_date=date.fromisoformat(row["record_date"]),
            flow=row["flow"],
            pain_level=row["pain_level"],
            medication=row["medication"],
            mood=row["mood"],
            notes=row["notes"],
        )
