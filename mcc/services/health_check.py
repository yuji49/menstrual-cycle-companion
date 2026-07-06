"""Dynamic health check — proactive vs reactive care (no in-chat disclaimer)."""

from __future__ import annotations

import re
from datetime import date, timedelta

from mcc.database.models import CycleSnapshot, UserPreferences
from mcc.prompts.templates import PromptBlock

DEFAULT_DISCLAIMER = "赛博会诊，仅供娱乐，请务必谨遵医嘱。"

# User-initiated health inquiry patterns (reactive mode)
REACTIVE_INQUIRY_PATTERNS = [
    r"怎么办",
    r"正常吗",
    r"是不是.*问题",
    r"要不要.*去",
    r"需要.*看",
    r"给.*建议",
    r"有什么建议",
    r"注意什么",
    r"该吃|能吃|可不可以吃",
    r"严重吗",
    r"为什么.*痛",
    r"怎么回事",
    r"什么情况",
    r"需不需要",
    r"好不好",
    r"可以吗",
]


class HealthCheckService:
    """Proactive care injection + reactive advice when user asks."""

    VETO_PHRASES = [
        "别去医院", "不想去医院", "别再提", "不要建议", "别说了", "闭嘴",
    ]

    def __init__(
        self,
        variance_threshold: float = 7.0,
        disclaimer: str = DEFAULT_DISCLAIMER,
    ) -> None:
        self.variance_threshold = variance_threshold
        self.disclaimer = disclaimer or DEFAULT_DISCLAIMER

    def should_block_medical_advice(self, prefs: UserPreferences) -> bool:
        if not prefs.medical_advice_veto:
            return False
        if prefs.veto_until and date.today() > prefs.veto_until:
            return False
        return True

    def detect_veto_in_message(self, message: str) -> bool:
        msg = message.lower()
        return any(p in msg for p in self.VETO_PHRASES)

    def is_user_health_inquiry(self, message: str) -> bool:
        """Detect when the user actively asks for health-related advice."""
        if not message or len(message.strip()) < 3:
            return False
        health_terms = [
            "痛", "疼", "医院", "医生", "药", "周期", "经期", "姨妈",
            "正常", "异常", "量", "血", "PMS", "经前", "备孕",
        ]
        has_health_context = any(t in message for t in health_terms)
        has_inquiry = any(re.search(p, message) for p in REACTIVE_INQUIRY_PATTERNS)
        return has_health_context and has_inquiry

    async def build_proactive_blocks(
        self,
        snapshot: CycleSnapshot,
        prefs: UserPreferences,
        persona_hint: str = "",
    ) -> list[PromptBlock]:
        """Inject only when proactive switch is ON — AI initiates care."""
        if self.should_block_medical_advice(prefs):
            return [self._veto_active_block()]

        blocks: list[PromptBlock] = []

        if snapshot.anomaly_detected:
            blocks.append(self._anomaly_block(snapshot, persona_hint))

        if snapshot.is_on_period:
            blocks.append(self._period_care_block(snapshot, persona_hint))

        return blocks

    async def build_reactive_blocks(
        self,
        snapshot: CycleSnapshot,
        prefs: UserPreferences,
        message: str,
        persona_hint: str = "",
    ) -> list[PromptBlock]:
        """User asked — allow in-character advice; never surface legal disclaimer in chat."""
        if not self.is_user_health_inquiry(message):
            return []

        if self.should_block_medical_advice(prefs):
            return [self._veto_active_block()]

        return [self._reactive_advice_block(snapshot, persona_hint)]

    def _veto_active_block(self) -> PromptBlock:
        return PromptBlock(
            channel="context",
            tag="mcc_medical_veto",
            content=(
                "<mcc_directive priority=\"critical\">\n"
                "用户已明确拒绝医学建议。本周期内：\n"
                "- 禁止提及医院、就诊、检查、任何医疗建议\n"
                "- 仅提供情绪陪伴与日常关怀\n"
                "- 顺着用户话题自然回应，绝不施压\n"
                "</mcc_directive>"
            ),
        )

    def _anomaly_block(self, snapshot: CycleSnapshot, persona_hint: str) -> PromptBlock:
        variance = snapshot.cycle_variance or 0
        return PromptBlock(
            channel="context",
            tag="mcc_anomaly_care",
            content=(
                "<mcc_implicit_care mode=\"proactive\">\n"
                f"周期数据：近几次周期波动较大（标准差约 {variance:.1f} 天）。\n"
                "【主动模式】请以你的人设自然表达关心——温柔询问、傲娇式担心均可。\n"
                "要求：严禁说教与施压；不要像模板提醒；用户转移话题立即跟随。\n"
                f"{f'人设参考：{persona_hint}' if persona_hint else ''}\n"
                "</mcc_implicit_care>"
            ),
        )

    def _period_care_block(self, snapshot: CycleSnapshot, persona_hint: str) -> PromptBlock:
        day = snapshot.day_in_cycle or 1
        return PromptBlock(
            channel="context",
            tag="mcc_period_care",
            content=(
                "<mcc_implicit_care mode=\"proactive\">\n"
                f"隐性变量已含「经期第 {day} 天」与语气/动作库，请勿重复播报。\n"
                "【主动模式】仅在对话自然触达时流露体贴，不要主动开启经期话题或小课堂。\n"
                f"{f'人设参考：{persona_hint}' if persona_hint else ''}\n"
                "</mcc_implicit_care>"
            ),
        )

    def _reactive_advice_block(self, snapshot: CycleSnapshot, persona_hint: str) -> PromptBlock:
        return PromptBlock(
            channel="context",
            tag="mcc_reactive_health",
            content=(
                "<mcc_health_advice mode=\"reactive\">\n"
                "用户主动询问健康/经期相关问题。\n"
                "你可以结合以下周期背景给出建议性回覆：\n"
                f"- 阶段：{snapshot.phase.value}\n"
                f"- 经期中：{'是' if snapshot.is_on_period else '否'}\n"
                f"- PMS 窗口：{'是' if snapshot.is_pms_window else '否'}\n"
                "要求：完全以角色口吻回答，像朋友聊天一样给生活经验即可；"
                "禁止念免责声明、禁止「仅供参考」「请咨询医生」等出戏套话；"
                "不做医学诊断，不要施压去医院。\n"
                f"{f'人设参考：{persona_hint}' if persona_hint else ''}\n"
                "</mcc_health_advice>"
            ),
        )

    def default_veto_until(self) -> date:
        return date.today() + timedelta(days=35)
