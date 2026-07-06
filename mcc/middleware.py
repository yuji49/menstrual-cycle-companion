"""Central orchestrator for all middleware modules."""

from __future__ import annotations

import os
from datetime import date
from typing import Any, Optional

from mcc.api.dashboard import DashboardAPI
from mcc.database.repository import CycleRepository
from mcc.modules.export.service import DataExportService, ExportFormat
from mcc.modules.export.import_service import DataImportService
from mcc.modules.multi_user.identity import UserContext, UserIdentityService
from mcc.services.config_sync import ConfigSyncService
from mcc.services.cycle_calculator import CycleCalculator
from mcc.services.cycle_context import CycleContextService
from mcc.services.emotion_lock import EmotionLockService
from mcc.services.health_check import HealthCheckService
from mcc.database.models import DailyStatus
from mcc.services.intent_capture import CaptureAction, IntentCaptureService
from mcc.services.period_entry_parser import (
    ParsedPeriodEntry,
    SymptomFields,
    format_date_cn,
)
from mcc.services.semantic_guard import SemanticGuardService
from mcc.prompts.templates import PromptBlock


class MiddlewareOrchestrator:
    """Wires database, services, and prompt injection for AstrBot or standalone use."""

    def __init__(self, config: dict[str, Any], data_dir: str, llm=None) -> None:
        self.config = config
        self.data_dir = data_dir
        db_path = os.path.join(data_dir, "mcc.db")
        self.repo = CycleRepository(db_path)
        self.calculator = CycleCalculator(
            pms_days_before=int(config.get("pms_days_before", 4)),
            variance_threshold=float(config.get("variance_alert_threshold", 7.0)),
        )
        self.identity = UserIdentityService(
            enabled=bool(config.get("enable_multi_user", False)),
        )
        self.intent = IntentCaptureService(
            keywords=list(config.get("custom_keywords") or []),
            threshold=float(config.get("semantic_threshold", 0.72)),
            llm=llm,
        )
        self.health = HealthCheckService(
            variance_threshold=float(config.get("variance_alert_threshold", 7.0)),
            disclaimer=str(
                config.get("health_check_disclaimer", "赛博会诊，仅供娱乐，请务必谨遵医嘱。")
            ),
        )
        self.guard = SemanticGuardService(llm=llm)
        self.emotion = EmotionLockService(
            enable_pms_shield=bool(config.get("enable_pms_shield", True)),
            enable_nsfw_lock=bool(config.get("enable_nsfw_lock", False)),
            nsfw_fallback_mode=str(config.get("nsfw_fallback_mode", "恒温抱睡、揉肚子、纯爱护理")),
        )
        self.dashboard = DashboardAPI(self.repo, self.calculator)
        self.export = DataExportService(self.repo)
        self.import_data = DataImportService(self.repo)
        self.config_sync = ConfigSyncService(self.repo)
        self.cycle_context = CycleContextService(
            self.repo,
            nsfw_fallback_mode=str(config.get("nsfw_fallback_mode", "恒温抱睡、揉肚子、纯爱护理")),
        )

    async def initialize(self) -> None:
        await self.repo.initialize()

    async def sync_config_entries(self, config: dict[str, Any] | None = None) -> dict[str, int]:
        cfg = config if config is not None else self.config
        result = await self.config_sync.sync_from_config(cfg)
        if self.config.get("enable_data_import", True):
            imported = await self.import_from_config(cfg)
            result["import_periods"] = imported.get("periods", 0)
            result["import_daily"] = imported.get("daily", 0)
        return result

    async def import_from_config(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = config if config is not None else self.config
        if not cfg.get("enable_data_import", True):
            return {"periods": 0, "daily": 0, "errors": []}

        user_id = self.record_user_id(cfg)
        json_raw = str(cfg.get("backup_import_json") or "").strip()
        text_raw = str(cfg.get("backup_import_text") or "").strip()

        if json_raw:
            return await self.import_data.import_json(json_raw, user_id)
        if text_raw:
            return await self.import_data.import_compact_text(text_raw, user_id)
        return {"periods": 0, "daily": 0, "errors": []}

    async def import_user_data(
        self,
        user_id: str,
        *,
        json_raw: str = "",
        file_path: str = "",
        use_latest_export: bool = False,
    ) -> dict[str, Any]:
        if not self.config.get("enable_data_import", True):
            raise PermissionError("数据导入功能未启用")

        if file_path:
            return await self.import_data.import_from_file(file_path, user_id)

        if use_latest_export:
            export_dir = os.path.join(self.data_dir, "exports")
            latest = self.import_data.find_latest_export(export_dir, user_id)
            if not latest:
                return {"periods": 0, "daily": 0, "errors": ["未找到该用户的历史导出文件"]}
            return await self.import_data.import_from_file(latest, user_id)

        if json_raw.strip():
            return await self.import_data.import_json(json_raw.strip(), user_id)

        return await self.import_from_config()

    def record_user_id(self, config: dict[str, Any] | None = None) -> str:
        cfg = config if config is not None else self.config
        return str(cfg.get("record_user_id") or "default").strip() or "default"

    def resolve_user(
        self,
        platform: str,
        sender_id: str,
        session_id: str = "",
        display_name: str = "",
    ) -> UserContext:
        return self.identity.resolve(platform, sender_id, session_id, display_name)

    async def _is_on_period(self, user_id: str) -> bool:
        active = await self.repo.get_active_period(user_id)
        return active is not None

    async def process_incoming_message(self, user_id: str, message: str) -> Optional[str]:
        """Handle silent capture and slash commands. Returns user feedback if any."""
        if not self.config.get("enable_silent_capture", True):
            slash = self.intent.parse_slash_command(message)
            if slash.action == CaptureAction.NONE:
                return None
        else:
            slash = None

        capture = slash or await self.intent.analyze_message(
            user_id,
            message,
            is_on_period=await self._is_on_period(user_id),
        )
        if capture.action == CaptureAction.NONE:
            return None

        if capture.action == CaptureAction.MEDICAL_VETO:
            await self.repo.set_medical_veto(
                user_id,
                active=True,
                until=self.health.default_veto_until(),
            )
            return None

        if capture.action == CaptureAction.PERIOD_START:
            return await self.period_start_on(user_id, capture.target_date)

        if capture.action == CaptureAction.PERIOD_END:
            return await self.period_end_on(user_id, capture.target_date)

        if capture.action == CaptureAction.PERIOD_BACKFILL:
            if capture.period_entry:
                return await self.apply_period_entry(user_id, capture.period_entry)
            return capture.raw_match or "补录格式不对，试试：/补录经期 2026.7.1-2026.7.5 量大 肚子痛"

        if capture.action == CaptureAction.STATUS_UPDATE:
            if capture.status:
                capture.status.user_id = user_id
                await self.repo.upsert_daily_status(capture.status)
                label = format_date_cn(capture.status.record_date)
                if capture.status.record_date == date.today():
                    return "已录入今日状态。"
                return f"已录入 {label} 的状态。"
            return capture.raw_match or "录入格式不对。"

        return None

    async def period_start_on(self, user_id: str, when: date | None = None) -> str:
        when = when or date.today()
        if when == date.today():
            await self.repo.start_period(user_id, when)
            return "已记录：经期开始 🌸"
        await self.repo.upsert_period_span(user_id, when, None)
        return f"已补录：经期始于 {format_date_cn(when)} 🌸"

    async def period_end_on(self, user_id: str, when: date | None = None) -> str:
        when = when or date.today()
        ended = await self.repo.end_period(user_id, when)
        if ended:
            if when == date.today():
                return "已记录：经期结束 ✨"
            return f"已记录：经期结束 ✨（至 {format_date_cn(when)}）"
        return "当前没有进行中的经期记录。若整段都漏记了，可用 /补录经期 起止日期。"

    async def apply_period_entry(self, user_id: str, entry: ParsedPeriodEntry) -> str:
        if entry.end_date and entry.end_date < entry.start_date:
            return "结束日期不能早于开始日期哦。"
        await self.repo.upsert_period_span(user_id, entry.start_date, entry.end_date)
        await self._save_symptoms(user_id, entry.start_date, entry.symptoms)
        start_label = format_date_cn(entry.start_date)
        if entry.end_date:
            end_label = format_date_cn(entry.end_date)
            extra = self._symptom_summary(entry.symptoms)
            if extra:
                return f"已补录经期：{start_label} 至 {end_label}（{extra}）✨"
            return f"已补录经期：{start_label} 至 {end_label} ✨"
        extra = self._symptom_summary(entry.symptoms)
        if extra:
            return f"已补录：经期始于 {start_label}（{extra}）🌸"
        return f"已补录：经期始于 {start_label} 🌸"

    async def modify_period_entry(
        self,
        user_id: str,
        entry: ParsedPeriodEntry,
        *,
        clear_end: bool = False,
    ) -> str:
        """Force overwrite an existing period matched by start_date."""
        if entry.end_date and entry.end_date < entry.start_date:
            return "结束日期不能早于开始日期哦。"

        ok = await self.repo.update_period_record(
            user_id,
            entry.start_date,
            end=entry.end_date,
            clear_end=clear_end,
        )
        if not ok:
            await self.repo.upsert_period_span(user_id, entry.start_date, entry.end_date)
            if clear_end:
                await self.repo.update_period_record(
                    user_id, entry.start_date, clear_end=True
                )

        start_label = format_date_cn(entry.start_date)
        if clear_end:
            return f"已修正：{start_label} 起的经期改为进行中（已清除结束日期）✅"
        if entry.end_date:
            end_label = format_date_cn(entry.end_date)
            return f"已修正经期：{start_label} 至 {end_label} ✅（已写入数据库，/导出数据 会同步）"
        return f"已修正：{start_label} 起的经期 ✅"

    async def modify_active_period_end(self, user_id: str, when: date) -> str:
        record = await self.repo.update_active_period(user_id, end=when)
        if not record:
            return "没有找到可修改的经期记录。先用 /经期列表 查看，或用 /修改经期 开始日期-结束日期。"
        start_label = format_date_cn(record.start_date)
        end_label = format_date_cn(when)
        return f"已修正结束日期：{start_label} 至 {end_label} ✅"

    async def modify_active_period_start(self, user_id: str, when: date) -> str:
        old = await self.repo.get_active_period(user_id)
        if not old:
            periods = await self.repo.get_periods(user_id, limit=1)
            old = periods[0] if periods else None
        if not old:
            return "没有找到可修改的经期记录。"
        ok = await self.repo.update_period_record(
            user_id, old.start_date, new_start=when
        )
        if not ok:
            return "修改失败，请用 /经期列表 确认开始日期后重试。"
        end_part = ""
        if old.end_date:
            end_part = f" 至 {format_date_cn(old.end_date)}"
        return f"已修正开始日期：{format_date_cn(when)}{end_part} ✅"

    async def delete_period(self, user_id: str, start: date) -> str:
        ok = await self.repo.delete_period_by_start(user_id, start)
        if not ok:
            return f"未找到开始于 {format_date_cn(start)} 的经期记录。发 /经期列表 查看现有记录。"
        return f"已删除 {format_date_cn(start)} 起的经期记录 ✅"

    async def format_period_list(self, user_id: str, limit: int = 8) -> str:
        periods = await self.repo.get_periods(user_id, limit=limit)
        if not periods:
            return "暂无经期记录。可用 /经期开始 或 /补录经期 添加。"
        lines = ["📋 经期记录（数据库中的真实数据）", ""]
        for p in periods:
            start_label = format_date_cn(p.start_date)
            if p.end_date:
                end_label = format_date_cn(p.end_date)
                lines.append(f"• {start_label} → {end_label}")
            else:
                lines.append(f"• {start_label} → 进行中")
        lines.append("")
        lines.append("修正错误：/修改经期 开始-结束  或  /修改经期结束 日期")
        return "\n".join(lines)

    async def _save_symptoms(
        self,
        user_id: str,
        record_date: date,
        symptoms: SymptomFields | None,
    ) -> None:
        if not symptoms:
            return
        if not (symptoms.flow or symptoms.pain_level or symptoms.medication or symptoms.notes):
            return
        status = DailyStatus(
            user_id=user_id,
            record_date=record_date,
            flow=symptoms.flow,
            pain_level=symptoms.pain_level,
            medication=symptoms.medication,
            notes=symptoms.notes,
        )
        await self.repo.upsert_daily_status(status)

    @staticmethod
    def _symptom_summary(symptoms: SymptomFields | None) -> str:
        if not symptoms:
            return ""
        parts: list[str] = []
        if symptoms.flow:
            parts.append(symptoms.flow)
        if symptoms.pain_level:
            parts.append("痛经")
        if symptoms.notes:
            for note in symptoms.notes.split("、"):
                if note not in parts and note != "痛经":
                    parts.append(note)
        if symptoms.medication:
            parts.append("用药")
        return "、".join(parts)

    async def build_llm_context(self, user_id: str, message: str) -> list[PromptBlock]:
        """Assemble implicit cycle background + optional reactive/proactive modules."""
        periods = await self.repo.get_periods(user_id)
        snapshot = self.calculator.compute_snapshot(periods)
        prefs = await self.repo.get_preferences(user_id)
        blocks: list[PromptBlock] = []

        # Core: implicit background (day X, history symptoms, tone/action) — always, no popups
        if self.config.get("enable_implicit_cycle_context", True):
            blocks.extend(
                await self.cycle_context.build_implicit_blocks(user_id, snapshot, periods, prefs)
            )

        # Proactive chat care: OFF by default; only when user explicitly enables
        if self.config.get("enable_proactive_health_check", False):
            blocks.extend(await self.health.build_proactive_blocks(snapshot, prefs))

        # Reactive: only when user actively asks health questions
        blocks.extend(await self.health.build_reactive_blocks(snapshot, prefs, message))

        emotion_state = self.emotion.evaluate(snapshot, prefs, message)
        blocks.extend(self.emotion.build_prompt_blocks(emotion_state, snapshot))

        if self.config.get("enable_semantic_guard", True):
            cycle_ctx = f"phase={snapshot.phase.value}, on_period={snapshot.is_on_period}"
            guard = await self.guard.analyze(message, cycle_ctx)
            if guard.triggered and guard.prompt_hint:
                blocks.append(
                    PromptBlock(
                        channel="context",
                        tag="mcc_semantic_guard",
                        content=f"<mcc_semantic_guard>\n{guard.prompt_hint}\n</mcc_semantic_guard>",
                    )
                )

        return self._dedupe_blocks(blocks)

    @staticmethod
    def _dedupe_blocks(blocks: list[PromptBlock]) -> list[PromptBlock]:
        seen: set[str] = set()
        result: list[PromptBlock] = []
        for block in blocks:
            if block.tag in seen:
                continue
            seen.add(block.tag)
            result.append(block)
        return result

    async def export_user_data(
        self,
        user_id: str,
        fmt: ExportFormat = ExportFormat.JSON,
    ) -> str:
        if not self.config.get("enable_data_export", True):
            raise PermissionError("数据导出功能未启用")
        return await self.export.export_user(user_id, fmt)

    async def export_user_compact(self, user_id: str) -> str:
        if not self.config.get("enable_data_export", True):
            raise PermissionError("数据导出功能未启用")
        return await self.export.export_user_compact(user_id)

    async def export_all_data(
        self,
        fmt: ExportFormat = ExportFormat.JSON,
    ) -> str:
        if not self.config.get("enable_data_export", True):
            raise PermissionError("数据导出功能未启用")
        if not self.config.get("enable_multi_user", False):
            raise PermissionError("全量导出需开启多用户模式")
        return await self.export.export_all(fmt)

    async def save_export_file(self, content: str, filename: str) -> str:
        export_dir = os.path.join(self.data_dir, "exports")
        return await self.export.save_export(content, export_dir, filename)
