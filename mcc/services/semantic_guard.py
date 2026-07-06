"""Semantic-level danger detection — LLM commonsense, not regex."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Protocol


class DangerCategory(str, Enum):
    COLD_FOOD = "cold_food"
    SPICY_FOOD = "spicy_food"
    LATE_NIGHT = "late_night"
    ALCOHOL = "alcohol"
    STIMULANT = "stimulant"
    OVEREXERTION = "overexertion"
    NONE = "none"


@dataclass
class GuardResult:
    triggered: bool
    category: DangerCategory = DangerCategory.NONE
    item: Optional[str] = None
    confidence: float = 0.0
    prompt_hint: Optional[str] = None


class LLMClient(Protocol):
    async def complete(self, system: str, user: str) -> str: ...


GUARD_SYSTEM = """你是经期健康情境分析器。用户可能在日常聊天中提及饮食或行为。
请用常识推理判断：该内容在经期/PMS 期间是否存在风险（生冷、辛辣、熬夜、饮酒、剧烈运动等）。
注意识别伪装安全的表述，例如「炒酸奶」本质是冷饮、「冰美式」「常温其实是冷的」等。

只返回 JSON：
{
  "triggered": true/false,
  "category": "cold_food|spicy_food|late_night|alcohol|stimulant|overexertion|none",
  "item": "具体物品或行为，无则空字符串",
  "confidence": 0.0-1.0
}"""


class SemanticGuardService:
    """Non-intrusive semantic interception for dangerous behaviors."""

    TRIGGER_VERBS = re.compile(
        r"(想|要|吃|喝|来|整|搞|熬夜|通宵|下单|点)(?!.*不)",
    )

    def __init__(self, llm: LLMClient | None = None, min_confidence: float = 0.7) -> None:
        self.llm = llm
        self.min_confidence = min_confidence

    async def analyze(self, message: str, cycle_context: str = "") -> GuardResult:
        if not self.TRIGGER_VERBS.search(message):
            return GuardResult(triggered=False)

        if self.llm:
            return await self._llm_analyze(message, cycle_context)
        return self._heuristic_analyze(message)

    async def _llm_analyze(self, message: str, cycle_context: str) -> GuardResult:
        user_prompt = message
        if cycle_context:
            user_prompt = f"[周期背景: {cycle_context}]\n{message}"
        try:
            raw = await self.llm.complete(GUARD_SYSTEM, user_prompt)
            data = self._parse_json(raw)
            triggered = bool(data.get("triggered"))
            confidence = float(data.get("confidence", 0))
            if not triggered or confidence < self.min_confidence:
                return GuardResult(triggered=False, confidence=confidence)
            category = DangerCategory(data.get("category", "none"))
            item = data.get("item") or None
            return GuardResult(
                triggered=True,
                category=category,
                item=item,
                confidence=confidence,
                prompt_hint=self._build_hint(category, item),
            )
        except Exception:
            return self._heuristic_analyze(message)

    def _heuristic_analyze(self, message: str) -> GuardResult:
        cold_hints = ["冰", "冷", "冻", "炒酸奶", "雪糕", "冰淇淋", "冰美式", "冷饮"]
        spicy_hints = ["辣", "火锅", "麻辣", "重口"]
        late_hints = ["熬夜", "通宵", "还没睡", "凌晨"]

        for hint in cold_hints:
            if hint in message:
                return GuardResult(
                    triggered=True,
                    category=DangerCategory.COLD_FOOD,
                    item=hint,
                    confidence=0.75,
                    prompt_hint=self._build_hint(DangerCategory.COLD_FOOD, hint),
                )
        for hint in spicy_hints:
            if hint in message:
                return GuardResult(
                    triggered=True,
                    category=DangerCategory.SPICY_FOOD,
                    item=hint,
                    confidence=0.75,
                    prompt_hint=self._build_hint(DangerCategory.SPICY_FOOD, hint),
                )
        for hint in late_hints:
            if hint in message:
                return GuardResult(
                    triggered=True,
                    category=DangerCategory.LATE_NIGHT,
                    item=hint,
                    confidence=0.75,
                    prompt_hint=self._build_hint(DangerCategory.LATE_NIGHT, hint),
                )
        return GuardResult(triggered=False)

    @staticmethod
    def _build_hint(category: DangerCategory, item: Optional[str]) -> str:
        item_str = f"「{item}」" if item else "该行为"
        hints = {
            DangerCategory.COLD_FOOD: (
                f"用户提到想吃/喝 {item_str}（可能经伪装的安全表述）。"
                "顺着当前话题自然劝阻，用关心而非命令口吻。"
                "不要生硬转场到「因为你在经期所以…」，保持聊天沉浸感。"
            ),
            DangerCategory.SPICY_FOOD: (
                f"用户提到 {item_str}，经期/经前可能刺激肠胃或加重不适。"
                "顺着话题轻轻提醒，可撒娇/担心式表达，禁止说教。"
            ),
            DangerCategory.LATE_NIGHT: (
                "用户似乎在熬夜或打算熬夜。"
                "自然关心睡眠，可以陪聊但温和催促休息，不要突然开启经期讲座。"
            ),
            DangerCategory.ALCOHOL: (
                "用户提到饮酒。顺着话题表达担心，不要列清单式禁忌。"
            ),
            DangerCategory.STIMULANT: (
                "用户提到刺激性饮食（如大量咖啡/浓茶）。温和提醒即可。"
            ),
            DangerCategory.OVEREXERTION: (
                "用户提到剧烈运动或过度劳累。自然表达担心。"
            ),
        }
        return hints.get(category, "顺着话题自然植入关心。")

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any]:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        return json.loads(raw)
