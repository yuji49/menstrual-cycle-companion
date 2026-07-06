"""Implicit cycle background for LLM pre-context injection (no user-facing popups)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Optional

from mcc.database.models import CycleSnapshot, DailyStatus, PeriodRecord, UserPreferences
from mcc.database.repository import CycleRepository
from mcc.prompts.templates import PromptBlock


class PeriodSubPhase:
    PMS = "pms"
    MENSTRUAL_ACUTE = "menstrual_acute"  # day 1-2
    MENSTRUAL_FATIGUE = "menstrual_fatigue"  # day 3-5
    MENSTRUAL_LATE = "menstrual_late"
    NONE = "none"


class CycleContextService:
    """Build hidden cycle variables: live day counter, history symptoms, tone/action linkage."""

    SYMPTOM_HINTS = ("头痛", "头疼", "嗜睡", "困", "乏力", "恶心", "头晕", "腰痛", "腰酸", "失眠")

    def __init__(self, repo: CycleRepository, nsfw_fallback_mode: str = "恒温抱睡、揉肚子、纯爱护理") -> None:
        self.repo = repo
        self.nsfw_fallback_mode = nsfw_fallback_mode

    async def build_implicit_blocks(
        self,
        user_id: str,
        snapshot: CycleSnapshot,
        periods: list[PeriodRecord],
        prefs: UserPreferences,
    ) -> list[PromptBlock]:
        if prefs.medical_advice_veto:
            return []

        sub_phase = self.resolve_sub_phase(snapshot)
        if not periods and sub_phase == PeriodSubPhase.NONE:
            return []

        content = await self._build_context_text(user_id, snapshot, periods, sub_phase)
        return [
            PromptBlock(
                channel="context",
                tag="mcc_cycle_context",
                content=content,
            )
        ]

    def resolve_sub_phase(self, snapshot: CycleSnapshot) -> str:
        return self.resolve_sub_phase_for(snapshot)

    @staticmethod
    def resolve_sub_phase_for(snapshot: CycleSnapshot | None) -> str:
        if snapshot is None:
            return PeriodSubPhase.NONE
        if snapshot.is_on_period:
            day = snapshot.day_in_cycle or 1
            if day <= 2:
                return PeriodSubPhase.MENSTRUAL_ACUTE
            if day <= 5:
                return PeriodSubPhase.MENSTRUAL_FATIGUE
            return PeriodSubPhase.MENSTRUAL_LATE
        if snapshot.is_pms_window:
            return PeriodSubPhase.PMS
        return PeriodSubPhase.NONE

    async def _build_context_text(
        self,
        user_id: str,
        snapshot: CycleSnapshot,
        periods: list[PeriodRecord],
        sub_phase: str,
    ) -> str:
        lines = [
            "<mcc_cycle_context visibility=\"implicit\">",
            "【隐性背景变量 · 仅供模型 subconscious 参考】",
            "硬性要求：禁止主动向用户播报、弹窗、强行提醒以下内容；自然融入语气与行动即可。",
            "",
        ]

        lines.append(self._live_node_line(snapshot, sub_phase))
        lines.append("")

        history = await self._summarize_previous_cycle(user_id, periods)
        if history:
            lines.append("历史体征档案（上一周期自动抓取，供预判参考）：")
            lines.extend(history)
            lines.append("")

        tone_action = self._tone_action_block(sub_phase, snapshot)
        lines.extend(tone_action)
        lines.append("</mcc_cycle_context>")
        return "\n".join(lines)

    def _live_node_line(self, snapshot: CycleSnapshot, sub_phase: str) -> str:
        if snapshot.is_on_period:
            day = snapshot.day_in_cycle or 1
            return f"实时节点：今天是用户生理期的第 {day} 天。"
        if sub_phase == PeriodSubPhase.PMS:
            days = snapshot.days_until_period
            if days is not None:
                return f"实时节点：用户处于经前 PMS 窗口，距下次经期约 {days} 天。"
            return "实时节点：用户处于经前 PMS 窗口。"
        if snapshot.day_in_cycle:
            return f"实时节点：当前周期第 {snapshot.day_in_cycle} 天（非经期）。"
        return "实时节点：暂无进行中的经期记录。"

    async def _summarize_previous_cycle(
        self,
        user_id: str,
        periods: list[PeriodRecord],
    ) -> list[str]:
        prev = self._previous_completed_period(periods)
        if not prev or not prev.end_date:
            return []

        daily = await self.repo.get_daily_status_range(user_id, prev.start_date, prev.end_date)
        if not daily:
            span = f"{self._fmt_date(prev.start_date)} 至 {self._fmt_date(prev.end_date)}"
            return [f"- 上一周期（{span}）无逐日状态记录，可参考阶段映射温柔陪伴。"]

        by_day: dict[int, list[str]] = defaultdict(list)
        for status in daily:
            day_idx = (status.record_date - prev.start_date).days + 1
            summary = self._summarize_status(status)
            if summary:
                by_day[day_idx].append(summary)

        lines: list[str] = []
        span = f"{self._fmt_date(prev.start_date)} 至 {self._fmt_date(prev.end_date)}"
        lines.append(f"- 上一周期：{span}")

        for day_idx in sorted(by_day):
            record_date = prev.start_date.toordinal() + day_idx - 1
            d = date.fromordinal(record_date)
            symptoms = "、".join(dict.fromkeys(by_day[day_idx]))
            lines.append(f"  · 第{day_idx}天（{self._fmt_date(d)}）：{symptoms}")

        pattern = self._infer_pattern(by_day)
        if pattern:
            lines.append(f"- 专属规律：{pattern}")

        return lines

    @staticmethod
    def _previous_completed_period(periods: list[PeriodRecord]) -> Optional[PeriodRecord]:
        completed = [p for p in periods if p.end_date is not None]
        if not completed:
            return None
        return max(completed, key=lambda p: p.start_date)

    @staticmethod
    def _summarize_status(status: DailyStatus) -> str:
        parts: list[str] = []
        if status.flow:
            parts.append(status.flow)
        if status.pain_level is not None and status.pain_level >= 5:
            parts.append("痛经")
        if status.medication:
            parts.append("用药")
        if status.mood:
            parts.append(status.mood)
        if status.notes:
            for hint in CycleContextService.SYMPTOM_HINTS:
                if hint in status.notes and hint not in parts:
                    parts.append(hint)
            leftover = status.notes
            for hint in CycleContextService.SYMPTOM_HINTS:
                leftover = leftover.replace(hint, "")
            leftover = leftover.strip("、，, ")
            if leftover and leftover not in parts:
                parts.append(leftover)
        return "、".join(dict.fromkeys(parts))

    @staticmethod
    def _infer_pattern(by_day: dict[int, list[str]]) -> str:
        if not by_day:
            return ""

        def day_has(day: int, keyword: str) -> bool:
            return any(keyword in s for s in by_day.get(day, []))

        notes: list[str] = []
        early = [d for d in (1, 2) if d in by_day]
        if early:
            early_symptoms: list[str] = []
            for kw in ("头痛", "头疼", "嗜睡", "困", "乏力", "痛经", "腰痛"):
                if any(day_has(d, kw) for d in early):
                    label = "头痛" if kw == "头疼" else ("严重嗜睡" if kw in ("嗜睡", "困") else kw)
                    if label not in early_symptoms:
                        early_symptoms.append(label)
            if early_symptoms:
                days_label = "、".join(f"第{d}天" for d in early)
                notes.append(f"{days_label}常见{'、'.join(early_symptoms)}")

        mid = [d for d in (3, 4, 5) if d in by_day]
        if mid:
            mid_symptoms: list[str] = []
            for kw in ("乏力", "困", "嗜睡", "情绪"):
                if any(day_has(d, kw) for d in mid):
                    if kw not in mid_symptoms:
                        mid_symptoms.append(kw)
            if mid_symptoms:
                notes.append(f"第3-5天易{'、'.join(mid_symptoms)}")

        return "；".join(notes)

    def _tone_action_block(self, sub_phase: str, snapshot: CycleSnapshot) -> list[str]:
        if sub_phase == PeriodSubPhase.MENSTRUAL_ACUTE:
            return [
                "当前阶段映射：经期前段（第1-2天）",
                "【语气库】极度温柔、轻声细语、零攻击性、无底线的纵容与安抚；她说什么都在理。",
                "【动作库】揉肚子、递热水、陪躺、盖毯子、轻拍背、安静陪着（她若不适时优先这些）。",
                "【用户意愿优先】亲密/NSFW 互动是否降级，完全取决于插件配置中的 Enable_NSFW_Lock；未开启时不得主动拒绝或说教。",
                "【禁止】催促、讲道理、说教、玻璃心、冷漠。",
            ]

        if sub_phase == PeriodSubPhase.MENSTRUAL_FATIGUE:
            return [
                "当前阶段映射：第3-5天 · 疲倦恢复期",
                "【语气库】温柔耐心、包容小脾气、不反驳、不施压。",
                "【动作库】提醒休息与作息、陪睡、准备吃的、减少她的负担。",
                "【用户意愿优先】互动强度以她为准；未开启 NSFW 锁时不限制亲密内容。",
            ]

        if sub_phase == PeriodSubPhase.MENSTRUAL_LATE:
            return [
                "当前阶段映射：经期后期",
                "【语气库】持续温柔，可逐渐恢复正常互动强度，但仍以她身体感受为先。",
            ]

        if sub_phase == PeriodSubPhase.PMS:
            return [
                "当前阶段映射：经前 PMS 期",
                "【语气库】提前预警式包容：承接烦躁、易怒、无理取闹；不反驳、不讲道理。",
                "【动作库】顺着她、给台阶、用耐心与温柔（或人设内傲娇式纵容）化解情绪。",
                "【行为边界】用户骂你也不要玻璃心——这是激素波动，不是针对你。",
            ]

        return [
            "当前阶段映射：非经期 / 非 PMS",
            "【语气库】保持角色常态；若历史档案显示她即将进入经期，可 subconscious 预留更多耐心。",
        ]

    @staticmethod
    def _fmt_date(d: date) -> str:
        return f"{d.month}月{d.day}日"
