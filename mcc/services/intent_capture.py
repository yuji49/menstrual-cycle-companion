"""Silent intent capture and slash command parsing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Any, Optional, Protocol

from mcc.database.models import DailyStatus
from mcc.services.period_entry_parser import (
    ParsedPeriodEntry,
    parse_dated_command,
    parse_period_backfill,
    parse_status_entry,
)


class CaptureAction(str, Enum):
    PERIOD_START = "period_start"
    PERIOD_END = "period_end"
    PERIOD_BACKFILL = "period_backfill"
    STATUS_UPDATE = "status_update"
    MEDICAL_VETO = "medical_veto"
    NONE = "none"


@dataclass
class CaptureResult:
    action: CaptureAction
    confidence: float = 0.0
    status: Optional[DailyStatus] = None
    period_entry: Optional[ParsedPeriodEntry] = None
    target_date: Optional[date] = None
    raw_match: Optional[str] = None


class LLMClient(Protocol):
    async def complete(self, system: str, user: str) -> str: ...


# Generic bad-luck rants — only checked after explicit keyword hit; see _is_negative_context
NEGATIVE_PATTERNS = [
    r"真倒霉",
    r"运气.*差",
    r"水逆",
    r"加班",
    r"考试",
    r"堵车",
    r"老板",
    r"项目",
]

MEDICAL_VETO_PATTERNS = [
    r"别.*提.*医院",
    r"不想.*去.*医院",
    r"不要.*建议",
    r"别再.*提",
    r"别说了",
    r"闭嘴",
    r"烦死了.*别",
]

SLASH_COMMANDS = {
    "经期开始": CaptureAction.PERIOD_START,
    "经期结束": CaptureAction.PERIOD_END,
}

# Silent capture: keyword alone is NOT enough — need an explicit signal below.
PERIOD_START_SIGNALS = re.compile(
    r"刚来|开始了|第一天|来了|开始|到了|到访|造访|光顾",
)
PERIOD_END_SIGNALS = re.compile(
    r"结束了|走了|最后一天|干净了|完事了|没了|完毕",
)
STATUS_SIGNALS = re.compile(
    r"痛|疼|量多|量少|用药|布洛芬|不舒服|腰酸|腰痛|肚子疼|小腹痛|"
    r"血|垫|恶心|头晕|乏力",
)


class IntentCaptureService:
    """Keyword lexicon + LLM semantic weighting for silent capture."""

    def __init__(
        self,
        keywords: list[str],
        threshold: float = 0.72,
        llm: LLMClient | None = None,
    ) -> None:
        self.keywords = keywords
        self.threshold = threshold
        self.llm = llm
        self._keyword_pattern = re.compile(
            "|".join(re.escape(k) for k in keywords if k),
            re.IGNORECASE,
        )

    def parse_slash_command(self, message: str) -> CaptureResult:
        text = message.strip()
        if not text.startswith("/"):
            return CaptureResult(action=CaptureAction.NONE)

        body = text.lstrip("/").strip()

        backfill_entry, backfill_err = parse_period_backfill(message)
        if body.startswith(("补录经期", "录入经期", "录入历史经期")):
            if backfill_entry:
                return CaptureResult(
                    action=CaptureAction.PERIOD_BACKFILL,
                    confidence=1.0,
                    period_entry=backfill_entry,
                    raw_match=body,
                )
            return CaptureResult(
                action=CaptureAction.PERIOD_BACKFILL,
                confidence=1.0,
                raw_match=backfill_err,
            )

        for cmd, action in SLASH_COMMANDS.items():
            if body == cmd or body.startswith(cmd + " "):
                when, _, _, _ = parse_dated_command(message, [cmd])
                return CaptureResult(
                    action=action,
                    confidence=1.0,
                    target_date=when,
                    raw_match=cmd,
                )

        status_entry, status_err = parse_status_entry(message)
        if body.startswith("录入状态"):
            if status_entry:
                status = DailyStatus(
                    user_id="",
                    record_date=status_entry.record_date,
                    flow=status_entry.symptoms.flow,
                    pain_level=status_entry.symptoms.pain_level,
                    medication=status_entry.symptoms.medication,
                    notes=status_entry.symptoms.notes,
                )
                return CaptureResult(
                    action=CaptureAction.STATUS_UPDATE,
                    confidence=1.0,
                    status=status,
                    raw_match=body,
                )
            return CaptureResult(
                action=CaptureAction.STATUS_UPDATE,
                confidence=1.0,
                raw_match=status_err,
            )

        return CaptureResult(action=CaptureAction.NONE)

    async def analyze_message(
        self,
        user_id: str,
        message: str,
        *,
        is_on_period: bool = False,
    ) -> CaptureResult:
        slash = self.parse_slash_command(message)
        if slash.action != CaptureAction.NONE:
            if slash.status:
                slash.status.user_id = user_id
            return slash

        if self._check_medical_veto(message):
            return CaptureResult(
                action=CaptureAction.MEDICAL_VETO,
                confidence=0.95,
                raw_match=message,
            )

        if not self._keyword_pattern.search(message):
            return CaptureResult(action=CaptureAction.NONE)

        if self._is_negative_context(message):
            return CaptureResult(action=CaptureAction.NONE, confidence=0.1)

        # During an ongoing period: only accept explicit end signals (no repeat start/status).
        if is_on_period:
            if PERIOD_END_SIGNALS.search(message):
                return CaptureResult(
                    action=CaptureAction.PERIOD_END,
                    confidence=0.9,
                    raw_match=message,
                )
            return CaptureResult(action=CaptureAction.NONE)

        confidence = await self._semantic_score(message)
        if confidence < self.threshold:
            return CaptureResult(action=CaptureAction.NONE, confidence=confidence)

        action = self._infer_action(message)
        if action == CaptureAction.NONE:
            return CaptureResult(action=CaptureAction.NONE, confidence=confidence)

        result = CaptureResult(action=action, confidence=confidence, raw_match=message)
        if action == CaptureAction.STATUS_UPDATE:
            result.status = self._extract_status(user_id, message)
        return result

    def _check_medical_veto(self, message: str) -> bool:
        return any(re.search(p, message) for p in MEDICAL_VETO_PATTERNS)

    def _is_negative_context(self, message: str) -> bool:
        """Only filter when keyword might be accidental — never block clear menstrual mentions."""
        if any(k in message for k in self.keywords if k):
            return False
        return any(re.search(p, message) for p in NEGATIVE_PATTERNS)

    async def _semantic_score(self, message: str) -> float:
        if not self.llm:
            return self._heuristic_score(message)

        prompt = (
            "你是语义分类器。判断用户消息是否与「月经周期/生理期/经期身体状态」相关。\n"
            "排除：单纯抱怨运气差、工作烦恼等与生理期无关的语境。\n"
            '只返回 JSON：{"relevant": true/false, "confidence": 0.0-1.0, "intent": "start|end|status|mention|none"}'
        )
        try:
            raw = await self.llm.complete(prompt, message)
            data = self._parse_json(raw)
            if not data.get("relevant"):
                return float(data.get("confidence", 0.2))
            return float(data.get("confidence", 0.8))
        except Exception:
            return self._heuristic_score(message)

    @staticmethod
    def _heuristic_score(message: str) -> float:
        score = 0.55
        menstrual_terms = ["痛", "血", "垫", "肚子", "腰", "开始", "结束", "来了", "走了"]
        for term in menstrual_terms:
            if term in message:
                score += 0.08
        return min(score, 0.95)

    @staticmethod
    def _infer_action(message: str) -> CaptureAction:
        if PERIOD_START_SIGNALS.search(message):
            return CaptureAction.PERIOD_START
        if PERIOD_END_SIGNALS.search(message):
            return CaptureAction.PERIOD_END
        if STATUS_SIGNALS.search(message):
            return CaptureAction.STATUS_UPDATE
        return CaptureAction.NONE

    @staticmethod
    def _extract_status(user_id: str, message: str) -> DailyStatus:
        status = DailyStatus(user_id=user_id, record_date=date.today())
        if "量多" in message:
            status.flow = "量多"
        elif "量少" in message:
            status.flow = "量少"
        if re.search(r"痛|疼", message):
            status.pain_level = 7
        if re.search(r"布洛芬|用药|吃药", message):
            status.medication = "已用药"
        return status

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any]:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        return json.loads(raw)
