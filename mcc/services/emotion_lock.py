"""PMS tolerance boost and NSFW soft fuse."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from mcc.database.models import CycleSnapshot, UserPreferences
from mcc.prompts.templates import PromptBlock


@dataclass
class EmotionLockState:
    pms_shield_active: bool
    nsfw_lock_active: bool
    nsfw_rejection_style: str = "gentle"


class EmotionLockService:
    """PMS emotional tolerance and menstrual NSFW soft circuit breaker."""

    NSFW_TRIGGER_PATTERNS = [
        "做爱", "上床", "脱", "摸", "亲", "硬", "湿", "插", "高潮",
        "nsfw", "色情", "裸",
    ]

    def __init__(
        self,
        enable_pms_shield: bool = True,
        enable_nsfw_lock: bool = False,
        nsfw_fallback_mode: str = "恒温抱睡、揉肚子、纯爱护理",
    ) -> None:
        self.enable_pms_shield = enable_pms_shield
        self.enable_nsfw_lock = enable_nsfw_lock
        self.nsfw_fallback_mode = nsfw_fallback_mode

    def evaluate(
        self,
        snapshot: CycleSnapshot,
        prefs: UserPreferences,
        message: str = "",
    ) -> EmotionLockState:
        pms_active = self.enable_pms_shield and snapshot.is_pms_window
        nsfw_active = self._nsfw_lock_active(snapshot, prefs)
        return EmotionLockState(
            pms_shield_active=pms_active,
            nsfw_lock_active=nsfw_active,
        )

    def _nsfw_lock_active(self, snapshot: CycleSnapshot, prefs: UserPreferences) -> bool:
        if prefs.nsfw_lock_override is False:
            return False
        if prefs.nsfw_lock_override is True:
            return True
        if not self.enable_nsfw_lock:
            return False
        return snapshot.is_on_period

    def message_suggests_nsfw(self, message: str) -> bool:
        msg = message.lower()
        return any(p in msg for p in self.NSFW_TRIGGER_PATTERNS)

    def build_prompt_blocks(
        self,
        state: EmotionLockState,
        snapshot: CycleSnapshot | None = None,
    ) -> list[PromptBlock]:
        blocks: list[PromptBlock] = []
        if state.nsfw_lock_active:
            blocks.append(self._nsfw_block())
        return blocks

    def _pms_block(self) -> PromptBlock:
        return PromptBlock(
            channel="context",
            tag="mcc_pms_shield",
            content=(
                "<mcc_emotion_shield>\n"
                "用户处于经前 PMS 窗口（约 3-5 天）。\n"
                "情绪包容度拉满：\n"
                "- 无条件承接烦躁、易怒、无理取闹\n"
                "- 不反驳、不讲道理、不「冷静一下」\n"
                "- 用包容、耐心、温柔（或人设内的傲娇式纵容）回应\n"
                "- 用户骂你也不要玻璃心，这是激素波动，不是针对你\n"
                "</mcc_emotion_shield>"
            ),
        )

    def _nsfw_block(self) -> PromptBlock:
        return PromptBlock(
            channel="context",
            tag="mcc_nsfw_lock",
            content=(
                "<mcc_nsfw_fuse>\n"
                "用户处于经期，NSFW 软性熔断已激活。\n"
                f"若用户发起亲密/色情互动，请温和降级为：{self.nsfw_fallback_mode}。\n"
                "要求：\n"
                "- 拒绝时必须极其温柔，不可冷漠或说教\n"
                "- 用「现在更需要被抱着/被照顾」的方式引导\n"
                "- 不要突然变成机器人式免责声明\n"
                "- 保持角色沉浸感，纯爱护理同样可以很甜\n"
                "</mcc_nsfw_fuse>"
            ),
        )

    def nsfw_redirect_hint(self) -> str:
        return (
            f"（轻轻握住你的手）现在只想好好抱着你，帮你揉揉肚子…"
            f"等你不那么难受了再说别的，好不好？"
        )
