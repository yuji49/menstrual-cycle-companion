"""Parse slash-command date ranges and symptom tokens for period backfill."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

DATE_TOKEN = (
    r"(?:"
    r"\d{4}[.\-/]\d{1,2}[.\-/]\d{1,2}|"
    r"\d{4}年\d{1,2}月\d{1,2}(?:日|号)?|"
    r"\d{1,2}月\d{1,2}(?:日|号)?|"
    r"\d{1,2}[.\-/]\d{1,2}"
    r")"
)
RANGE_SEP = r"[-~～至到]+"
SINGLE_DATE_PATTERNS = [
    re.compile(rf"^({DATE_TOKEN})(?:\s+(.*))?$", re.IGNORECASE),
]

FLOW_ALIASES = {
    "量多": "量多",
    "量大": "量多",
    "量很大": "量多",
    "量少": "量少",
    "量小": "量少",
    "正常": "正常",
}
PAIN_TERMS = ("痛经", "肚子痛", "腹痛", "小腹痛", "姨妈痛", "痛")
BACK_PAIN_TERMS = ("腰痛", "腰酸", "腰酸")
MED_TERMS = ("用药", "布洛芬", "吃药", "服药")


@dataclass
class SymptomFields:
    flow: Optional[str] = None
    pain_level: Optional[int] = None
    medication: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class ParsedPeriodEntry:
    start_date: date
    end_date: Optional[date] = None
    symptoms: SymptomFields | None = None


@dataclass
class ParsedStatusEntry:
    record_date: date
    symptoms: SymptomFields


def strip_command_prefix(message: str, commands: list[str]) -> str:
    body = message.strip().lstrip("/").strip()
    for cmd in sorted(commands, key=len, reverse=True):
        if body == cmd:
            return ""
        prefix = cmd + " "
        if body.startswith(prefix):
            return body[len(prefix) :].strip()
    return body


def parse_date_token(token: str, default_year: int | None = None) -> date | None:
    token = token.strip()
    if not token:
        return None
    year_hint = default_year or date.today().year

    match = re.match(r"^(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})$", token)
    if match:
        y, mo, d = (int(match.group(i)) for i in range(1, 4))
        return _safe_date(y, mo, d)

    match = re.match(r"^(\d{4})年(\d{1,2})月(\d{1,2})(?:日|号)?$", token)
    if match:
        y, mo, d = (int(match.group(i)) for i in range(1, 4))
        return _safe_date(y, mo, d)

    match = re.match(r"^(\d{1,2})月(\d{1,2})(?:日|号)?$", token)
    if match:
        mo, d = int(match.group(1)), int(match.group(2))
        return _safe_date(year_hint, mo, d)

    match = re.match(r"^(\d{1,2})[.\-/](\d{1,2})$", token)
    if match:
        mo, d = int(match.group(1)), int(match.group(2))
        return _safe_date(year_hint, mo, d)

    return None


def split_date_range(text: str) -> tuple[date | None, date | None, str]:
    text = text.strip()
    if not text:
        return None, None, ""

    parts = re.split(RANGE_SEP, text, maxsplit=1)
    if len(parts) == 2:
        start_tok = parts[0].strip()
        end_part = parts[1].strip()
        end_split = re.split(r"\s+", end_part, maxsplit=1)
        end_tok = end_split[0]
        rest = end_split[1].strip() if len(end_split) > 1 else ""
        start_d = parse_date_token(start_tok)
        end_d = parse_date_token(end_tok, default_year=start_d.year if start_d else None)
        if start_d and end_d and end_d < start_d:
            end_d = parse_date_token(end_tok, default_year=start_d.year)
        if start_d and end_d:
            return start_d, end_d, rest

    for pattern in SINGLE_DATE_PATTERNS:
        match = pattern.match(text)
        if match:
            start_d = parse_date_token(match.group(1))
            rest = (match.group(2) or "").strip()
            if start_d:
                return start_d, None, rest

    return None, None, text


def parse_symptoms(text: str) -> SymptomFields:
    fields = SymptomFields()
    if not text.strip():
        return fields

    notes: list[str] = []
    for alias, flow in FLOW_ALIASES.items():
        if alias in text:
            fields.flow = flow
            break

    if any(term in text for term in PAIN_TERMS):
        fields.pain_level = 7
        notes.append("痛经")

    if any(term in text for term in BACK_PAIN_TERMS):
        notes.append("腰痛")

    for term in MED_TERMS:
        if term in text:
            fields.medication = "已用药"
            break

    leftover = text
    for token in list(FLOW_ALIASES) + list(PAIN_TERMS) + list(BACK_PAIN_TERMS) + list(MED_TERMS):
        leftover = leftover.replace(token, " ")
    leftover = re.sub(r"\s+", " ", leftover).strip()
    if leftover:
        notes.append(leftover)

    if notes:
        fields.notes = "、".join(dict.fromkeys(notes))
    return fields


def parse_period_backfill(message: str) -> tuple[ParsedPeriodEntry | None, str | None]:
    body = strip_command_prefix(message, ["补录经期", "录入经期", "录入历史经期"])
    if not body:
        return None, "请写上日期，例如：/补录经期 2026.7.1-2026.7.5 量大 肚子痛"

    start_d, end_d, rest = split_date_range(body)
    if not start_d:
        return None, "日期没认出来。试试：2026.7.1-2026.7.5 或 7月1日-7月5日"

    return ParsedPeriodEntry(
        start_date=start_d,
        end_date=end_d,
        symptoms=parse_symptoms(rest),
    ), None


MODIFY_PERIOD_COMMANDS = ["修改经期", "更正经期", "修改时间"]
MODIFY_END_COMMANDS = ["修改经期结束", "更正经期结束"]
MODIFY_START_COMMANDS = ["修改经期开始", "更正经期开始"]
ONGOING_MARKERS = re.compile(r"(进行中|未结束|还没结束)$")


def parse_modify_period(message: str) -> tuple[ParsedPeriodEntry | None, bool, str | None]:
    """Parse /修改经期 — returns (entry, clear_end, error)."""
    body = strip_command_prefix(message, MODIFY_PERIOD_COMMANDS)
    if not body:
        return (
            None,
            False,
            "例如：/修改经期 2026.7.1-2026.7.5\n"
            "或：/修改经期 2026.7.1 进行中（清除错误的结束日期）",
        )

    clear_end = bool(ONGOING_MARKERS.search(body.strip()))
    if clear_end:
        body = ONGOING_MARKERS.sub("", body).strip()

    start_d, end_d, _rest = split_date_range(body)
    if not start_d:
        if clear_end and body:
            start_d = parse_date_token(body)
        if not start_d:
            return None, False, "请写上要修改的那次经期的开始日期，例如：/修改经期 2026.7.1-2026.7.5"

    if not clear_end and end_d is None and body.rstrip().endswith("-"):
        clear_end = True

    if end_d and end_d < start_d:
        return None, False, "结束日期不能早于开始日期哦。"

    return (
        ParsedPeriodEntry(start_date=start_d, end_date=end_d if not clear_end else None),
        clear_end,
        None,
    )


def parse_modify_period_end(message: str) -> tuple[date | None, str | None]:
    body = strip_command_prefix(message, MODIFY_END_COMMANDS)
    if not body:
        return None, "例如：/修改经期结束 2026.7.5"
    when, _, rest, _ = parse_dated_command(message, MODIFY_END_COMMANDS)
    if when:
        return when, None
    if rest.strip():
        when = parse_date_token(rest.strip())
        if when:
            return when, None
    return None, "日期没认出来。试试：/修改经期结束 2026.7.5"


def parse_modify_period_start(message: str) -> tuple[date | None, str | None]:
    body = strip_command_prefix(message, MODIFY_START_COMMANDS)
    if not body:
        return None, "例如：/修改经期开始 2026.7.1"
    when, _, rest, _ = parse_dated_command(message, MODIFY_START_COMMANDS)
    if when:
        return when, None
    if rest.strip():
        when = parse_date_token(rest.strip())
        if when:
            return when, None
    return None, "日期没认出来。试试：/修改经期开始 2026.7.1"


def parse_delete_period(message: str) -> tuple[date | None, str | None]:
    body = strip_command_prefix(message, ["删除经期", "删除记录"])
    if not body:
        return None, "例如：/删除经期 2026.7.1（按开始日期删除整段记录）"
    when, _, rest, _ = parse_dated_command(message, ["删除经期", "删除记录"])
    if when:
        return when, None
    when = parse_date_token(body.strip())
    if when:
        return when, None
    return None, "请写上要删除的经期开始日期。"


def parse_dated_command(
    message: str,
    commands: list[str],
) -> tuple[date | None, date | None, str, str | None]:
    body = strip_command_prefix(message, commands)
    start_d, end_d, rest = split_date_range(body)
    if start_d:
        return start_d, end_d, rest, None
    if body and not start_d:
        return None, None, body, None
    return None, None, "", None


def parse_status_entry(message: str) -> tuple[ParsedStatusEntry | None, str | None]:
    body = strip_command_prefix(message, ["录入状态"])
    if not body:
        return None, "例如：/录入状态 量多 或 /录入状态 2026.7.2 量大 肚子痛"

    record_date, _, rest, _ = parse_dated_command(message, ["录入状态"])
    record_date = record_date or date.today()
    symptoms = parse_symptoms(rest or body)

    if not (symptoms.flow or symptoms.pain_level or symptoms.medication or symptoms.notes):
        legacy = re.match(r"^(量多|量少|正常|痛经|用药)(?:\s+(.+))?$", body)
        if legacy:
            tag, extra = legacy.groups()
            symptoms = SymptomFields()
            if tag in ("量多", "量少", "正常"):
                symptoms.flow = tag
            elif tag == "痛经":
                symptoms.pain_level = 6
                symptoms.notes = extra or "痛经"
            elif tag == "用药":
                symptoms.medication = extra or "已用药"
        else:
            return None, "没认出要录什么。可以写：量多、量少、痛经、肚子痛、腰痛、用药"

    return ParsedStatusEntry(record_date=record_date, symptoms=symptoms), None


def format_date_cn(d: date) -> str:
    return f"{d.year}年{d.month}月{d.day}日"


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None
