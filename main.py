"""
生理期的暖心小贴士 — AstrBot Star 插件入口

Compatible with AstrBot >= 4.20.1
Install: copy to AstrBot data/plugins/menstrual_cycle_companion/
"""

from __future__ import annotations

import os
import sys

# Ensure plugin root is importable (AstrBot loads main.py as a module)
_PLUGIN_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

# Avoid stale mcc modules after failed reload / reinstall (generic package name).
for _mod in list(sys.modules):
    if _mod == "mcc" or _mod.startswith("mcc."):
        del sys.modules[_mod]

_MCC_DIR = os.path.join(_PLUGIN_ROOT, "mcc")
if not os.path.isdir(_MCC_DIR):
    raise ImportError(
        "安装不完整：未找到 mcc/ 目录。"
        "请重新打包 zip，必须包含 main.py、metadata.yaml 和整个 mcc/ 文件夹。"
        "可用 scripts/pack-plugin.ps1 一键打包。"
    )

from datetime import datetime

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star
from quart import jsonify, request

from mcc.middleware import MiddlewareOrchestrator
from mcc.modules.export.service import DataExportService, ExportFormat

PLUGIN_NAME = "menstrual_cycle_companion"

PHASE_LABELS = {
    "menstrual": "经期",
    "follicular": "卵泡期",
    "ovulation": "排卵期",
    "luteal": "黄体期",
    "pms": "经前 PMS",
    "unknown": "未知",
}

# TextPart — AstrBot 4.20.1 uses core.agent.message; newer versions may expose api.provider.entities
try:
    from astrbot.core.agent.message import TextPart
except ImportError:
    try:
        from astrbot.api.provider.entities import TextPart  # type: ignore
    except ImportError:
        from astrbot.core.provider.entities import TextPart  # type: ignore


def _make_text_part(text: str):
    """Create TextPart with optional mark_as_temp for newer AstrBot versions."""
    part = TextPart(text=text)
    mark_temp = getattr(part, "mark_as_temp", None)
    if callable(mark_temp):
        return mark_temp()
    return part


class LLMAdapter:
    """Bridge AstrBot provider to middleware LLM interface."""

    def __init__(self, context: Context, provider_id: str = "") -> None:
        self.context = context
        self.provider_id = provider_id

    async def complete(self, system: str, user: str) -> str:
        try:
            provider = None
            if self.provider_id:
                getter = getattr(self.context, "get_provider_by_id", None)
                if callable(getter):
                    provider = getter(self.provider_id)
            if not provider:
                provider = self.context.get_using_provider()
            if not provider:
                return ""
            resp = await provider.text_chat(
                prompt=user,
                system_prompt=system,
                contexts=[],
            )
            completion = getattr(resp, "completion_text", None) or getattr(resp, "text", "")
            return completion or ""
        except Exception as e:
            logger.warning(f"[MCC] LLM adapter error: {e}")
            return ""


class MenstrualCycleCompanion(Star):
    """AstrBot plugin: 生理期的暖心小贴士."""

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.plugin_config = dict(config)
        data_dir = self._resolve_data_dir(context)
        llm = LLMAdapter(context, config.get("review_provider", ""))
        self.mcc = MiddlewareOrchestrator(self.plugin_config, data_dir, llm=llm)
        self._ready = False
        self._register_web_apis(context)

    def _register_web_apis(self, context: Context) -> None:
        """Backend APIs for Plugin Page「周期录入」(AstrBot >= 4.20.1 /api/plug/...)."""
        routes = [
            (f"/{PLUGIN_NAME}/config/user", self.web_config_user, ["GET"], "录入页默认用户"),
            (f"/{PLUGIN_NAME}/overview", self.web_overview, ["GET"], "周期概览"),
            (f"/{PLUGIN_NAME}/calendar", self.web_calendar, ["GET"], "日历数据"),
            (f"/{PLUGIN_NAME}/period", self.web_period, ["POST"], "标记经期"),
            (f"/{PLUGIN_NAME}/daily", self.web_daily, ["POST"], "保存每日状态"),
            (f"/{PLUGIN_NAME}/import", self.web_import, ["POST"], "批量导入数据"),
            (f"/{PLUGIN_NAME}/preferences", self.web_preferences, ["POST"], "更新偏好"),
        ]
        for route, handler, methods, desc in routes:
            context.register_web_api(route, handler, methods, desc)

    def _web_user_id(self, payload: dict | None = None) -> str:
        if payload and payload.get("user_id"):
            return str(payload["user_id"])
        q = request.args.get("user_id")
        if q:
            return str(q)
        return self.mcc.record_user_id()

    async def web_config_user(self):
        return jsonify({
            "user_id": self.mcc.record_user_id(),
            "disclaimer": self.plugin_config.get(
                "health_check_disclaimer",
                "赛博会诊，仅供娱乐，请务必谨遵医嘱。",
            ),
        })

    async def web_overview(self):
        user_id = self._web_user_id()
        await self._ensure_ready()
        data = await self.mcc.dashboard.get_overview(user_id)
        data["disclaimer"] = self.plugin_config.get(
            "health_check_disclaimer",
            "赛博会诊，仅供娱乐，请务必谨遵医嘱。",
        )
        return jsonify(data)

    async def web_calendar(self):
        user_id = self._web_user_id()
        await self._ensure_ready()
        year = int(request.args.get("year", datetime.now().year))
        month = int(request.args.get("month", datetime.now().month))
        data = await self.mcc.dashboard.get_calendar(user_id, year, month)
        return jsonify(data)

    async def web_period(self):
        await self._ensure_ready()
        payload = await request.get_json(silent=True) or {}
        user_id = self._web_user_id(payload)
        from datetime import date as date_cls

        target = date_cls.fromisoformat(payload["date"]) if payload.get("date") else None
        data = await self.mcc.dashboard.update_period(
            user_id, payload.get("action", ""), target
        )
        return jsonify(data)

    async def web_daily(self):
        await self._ensure_ready()
        payload = await request.get_json(silent=True) or {}
        user_id = self._web_user_id(payload)
        data = await self.mcc.dashboard.update_daily_status(user_id, payload)
        return jsonify(data)

    async def web_import(self):
        await self._ensure_ready()
        payload = await request.get_json(silent=True) or {}
        user_id = self._web_user_id(payload)
        try:
            if payload.get("file_path"):
                result = await self.mcc.import_user_data(
                    user_id, file_path=str(payload["file_path"])
                )
            elif payload.get("use_latest_export"):
                result = await self.mcc.import_user_data(
                    user_id, use_latest_export=True
                )
            else:
                raw = payload.get("json") or payload.get("data") or ""
                result = await self.mcc.import_user_data(user_id, json_raw=str(raw))
            return jsonify({"ok": True, **result})
        except PermissionError as e:
            return jsonify({"ok": False, "error": str(e)}), 403
        except Exception as e:
            logger.error(f"[MCC] Import failed: {e}")
            return jsonify({"ok": False, "error": str(e)}), 400

    async def web_preferences(self):
        await self._ensure_ready()
        payload = await request.get_json(silent=True) or {}
        user_id = self._web_user_id(payload)
        body = {k: v for k, v in payload.items() if k != "user_id"}
        data = await self.mcc.dashboard.update_preferences(user_id, body)
        return jsonify(data)

    @staticmethod
    def _resolve_data_dir(context: Context) -> str:
        base = getattr(context, "data_dir", None) or os.path.join(os.getcwd(), "data")
        mcc_dir = os.path.join(base, "mcc")
        os.makedirs(mcc_dir, exist_ok=True)
        return mcc_dir

    def _user_id(self, event: AstrMessageEvent) -> str:
        # Personal mode: panel manual entries go to record_user_id (default).
        if not self.plugin_config.get("enable_multi_user", False):
            return self.mcc.record_user_id(self.plugin_config)

        platform = getattr(event, "platform", None) or getattr(
            getattr(event, "message_obj", None), "type", "unknown"
        )
        if hasattr(platform, "name"):
            platform = platform.name
        platform = str(platform)
        ctx = self.mcc.resolve_user(
            platform=platform,
            sender_id=event.get_sender_id(),
            session_id=getattr(getattr(event, "message_obj", None), "session_id", "") or "",
            display_name=event.get_sender_name(),
        )
        return ctx.canonical_id

    async def initialize(self) -> None:
        """Plugin load + config panel / backup import sync."""
        await self.mcc.initialize()
        try:
            synced = await self.mcc.sync_config_entries(self.plugin_config)
        except Exception as e:
            logger.warning(f"[MCC] config sync skipped: {e}")
            synced = {"periods": 0, "daily": 0}
        if synced.get("periods") or synced.get("daily"):
            logger.info(f"[MCC] 配置面板手动录入已同步: {synced}")
        if synced.get("import_periods") or synced.get("import_daily"):
            logger.info(
                f"[MCC] 备份数据已导入: periods={synced.get('import_periods', 0)}, "
                f"daily={synced.get('import_daily', 0)}"
            )
        self._ready = True
        logger.info("[MCC] 生理期的暖心小贴士 initialized")

    async def _ensure_ready(self) -> None:
        """Run on each command so config-panel saves take effect without reload."""
        await self.mcc.initialize()
        try:
            await self.mcc.sync_config_entries(self.plugin_config)
        except Exception as e:
            logger.warning(f"[MCC] config sync skipped: {e}")
        self._ready = True

    @filter.command("经期开始")
    async def cmd_period_start(self, event: AstrMessageEvent):
        """手动标记经期开始，可带日期如 /经期开始 2026.7.1"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        feedback = await self.mcc.process_incoming_message(user_id, event.message_str.strip())
        yield event.plain_result(feedback or "已记录：经期开始 🌸")

    @filter.command("经期结束")
    async def cmd_period_end(self, event: AstrMessageEvent):
        """手动标记经期结束，可带日期如 /经期结束 2026.7.5"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        feedback = await self.mcc.process_incoming_message(user_id, event.message_str.strip())
        yield event.plain_result(feedback or "已记录：经期结束 ✨")

    @filter.command("补录经期", alias={"录入经期", "录入历史经期"})
    async def cmd_backfill_period(self, event: AstrMessageEvent):
        """补录整段或漏记的经期，如 /补录经期 2026.7.1-2026.7.5 量大 肚子痛"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        feedback = await self.mcc.process_incoming_message(user_id, event.message_str.strip())
        yield event.plain_result(
            feedback or "例如：/补录经期 2026.7.1-2026.7.5 量大 肚子痛 腰痛"
        )

    @filter.command("修改经期", alias={"更正经期", "修改时间"})
    async def cmd_modify_period(self, event: AstrMessageEvent):
        """强制修正某次经期的起止日期（写入数据库，导出会同步）"""
        await self._ensure_ready()
        from mcc.services.period_entry_parser import parse_modify_period

        user_id = self._user_id(event)
        entry, clear_end, err = parse_modify_period(event.message_str.strip())
        if err:
            yield event.plain_result(err)
            return
        assert entry is not None
        feedback = await self.mcc.modify_period_entry(user_id, entry, clear_end=clear_end)
        yield event.plain_result(feedback)

    @filter.command("修改经期结束", alias={"更正经期结束"})
    async def cmd_modify_period_end(self, event: AstrMessageEvent):
        """修正最近一条经期的结束日期"""
        await self._ensure_ready()
        from mcc.services.period_entry_parser import parse_modify_period_end

        user_id = self._user_id(event)
        when, err = parse_modify_period_end(event.message_str.strip())
        if err:
            yield event.plain_result(err)
            return
        assert when is not None
        feedback = await self.mcc.modify_active_period_end(user_id, when)
        yield event.plain_result(feedback)

    @filter.command("修改经期开始", alias={"更正经期开始"})
    async def cmd_modify_period_start(self, event: AstrMessageEvent):
        """修正最近一条经期的开始日期"""
        await self._ensure_ready()
        from mcc.services.period_entry_parser import parse_modify_period_start

        user_id = self._user_id(event)
        when, err = parse_modify_period_start(event.message_str.strip())
        if err:
            yield event.plain_result(err)
            return
        assert when is not None
        feedback = await self.mcc.modify_active_period_start(user_id, when)
        yield event.plain_result(feedback)

    @filter.command("经期列表", alias={"经期记录", "查看经期"})
    async def cmd_period_list(self, event: AstrMessageEvent):
        """查看数据库中已保存的经期起止（含聊天自动记录的）"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        text = await self.mcc.format_period_list(user_id)
        yield event.plain_result(text)

    @filter.command("删除经期", alias={"删除记录"})
    async def cmd_delete_period(self, event: AstrMessageEvent):
        """按开始日期删除一条错误的经期记录"""
        await self._ensure_ready()
        from mcc.services.period_entry_parser import parse_delete_period

        user_id = self._user_id(event)
        start, err = parse_delete_period(event.message_str.strip())
        if err:
            yield event.plain_result(err)
            return
        assert start is not None
        feedback = await self.mcc.delete_period(user_id, start)
        yield event.plain_result(feedback)

    @filter.command("录入状态")
    async def cmd_log_status(self, event: AstrMessageEvent):
        """录入身体状况，如 /录入状态 量多 或 /录入状态 2026.7.2 量大 肚子痛"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        msg = event.message_str.strip()
        feedback = await self.mcc.process_incoming_message(
            user_id, msg if msg.startswith("/") else f"/{msg}"
        )
        yield event.plain_result(feedback or "已录入今日状态。")

    @filter.command("周期概览")
    async def cmd_overview(self, event: AstrMessageEvent):
        """查看当前周期概览"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        overview = await self.mcc.dashboard.get_overview(user_id)
        snap = overview["snapshot"]
        active = overview.get("active_period")
        phase_label = PHASE_LABELS.get(snap["phase"], snap["phase"])
        lines = [
            "📊 周期概览",
            f"阶段：{phase_label}",
        ]
        if snap["is_on_period"] and active:
            lines.append(f"本次经期：{active['start_date']} 起（进行中）")
            if snap["day_in_cycle"]:
                lines.append(f"今天是本次经期第 {snap['day_in_cycle']} 天")
        elif snap["day_in_cycle"]:
            lines.append(f"周期第 {snap['day_in_cycle']} 天")
        else:
            lines.append("周期第 ? 天")
        if snap["phase"] == "unknown" and not active:
            lines.append(
                "💡 暂无经期记录。请在配置面板录入后点「保存」，或发 /经期开始 2026.6.30"
            )
        if snap["days_until_period"] is not None:
            lines.append(f"距下次经期约 {snap['days_until_period']} 天")
        if snap["is_pms_window"]:
            lines.append("🛡️ PMS 情绪护盾已激活")
        if snap["is_on_period"] and self.plugin_config.get("enable_nsfw_lock"):
            lines.append("💤 NSFW 软性熔断中")
        if snap["anomaly_detected"]:
            lines.append("⚠️ 周期波动较大")
        if self.plugin_config.get("enable_proactive_health_check"):
            lines.append("💬 主动赛博问诊：已开启")
        else:
            lines.append("💬 主动赛博问诊：已关闭（询问时仍可建议）")
        if not self.plugin_config.get("enable_semantic_guard", True):
            lines.append("🔓 语义拦截：已关闭")
        if overview["preferences"]["medical_advice_veto"]:
            lines.append("🚫 医学建议已暂停（用户一票否决）")
        yield event.plain_result("\n".join(lines))

    @filter.command("停止医学建议")
    async def cmd_veto_medical(self, event: AstrMessageEvent):
        """一票否决：本周期内停止所有医学建议推送"""
        await self._ensure_ready()
        user_id = self._user_id(event)
        await self.mcc.repo.set_medical_veto(
            user_id,
            active=True,
            until=self.mcc.health.default_veto_until(),
        )
        yield event.plain_result("好的，不会再提医院或医学建议了。我会一直陪着你。")

    @filter.command("导出数据")
    async def cmd_export_data(self, event: AstrMessageEvent):
        """导出备份。默认在聊天里直接返回可复制内容（无需服务器权限）"""
        await self._ensure_ready()
        if not self.plugin_config.get("enable_data_export", True):
            yield event.plain_result("数据导出功能未启用，请在插件配置中开启。")
            return
        user_id = self._user_id(event)
        body = event.message_str.strip().lstrip("/").strip()
        use_file = "文件" in body or "file" in body.lower()
        use_compact = "简版" in body or "文本" in body
        try:
            if use_compact:
                content = await self.mcc.export_user_compact(user_id)
                header = "✅ 简易备份（复制下面全部内容，粘贴到配置「简易文本导入」）：\n\n"
                for chunk in DataExportService.split_for_chat(header + content):
                    yield event.plain_result(chunk)
                return

            content = await self.mcc.export_user_data(user_id, ExportFormat.JSON)

            if use_file:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                safe_id = user_id.replace(":", "_").replace("/", "_")[:32]
                filename = f"mcc_export_{safe_id}_{ts}.json"
                path = await self.mcc.save_export_file(content, filename)
                yield event.plain_result(
                    f"✅ 数据已导出至服务器：\n{path}\n\n"
                    "若无服务器权限，请用 /导出数据 或 /导出数据 简版"
                )
                return

            chunks = DataExportService.split_for_chat(content)
            if len(chunks) == 1:
                yield event.plain_result(
                    "✅ 备份 JSON（长按复制下面全部内容，存到记事本；"
                    "重装后粘贴到配置「JSON 备份导入」）：\n\n"
                    + chunks[0]
                )
                return

            yield event.plain_result(
                f"✅ 备份 JSON 较长，分 {len(chunks)} 段发送。请按顺序复制合并后保存："
            )
            for index, chunk in enumerate(chunks, start=1):
                yield event.plain_result(f"--- 第 {index}/{len(chunks)} 段 ---\n{chunk}")
        except Exception as e:
            logger.error(f"[MCC] Export failed: {e}")
            yield event.plain_result(f"导出失败：{e}")

    @filter.command("导入数据")
    async def cmd_import_data(self, event: AstrMessageEvent):
        """批量导入历史经期与每日状态。/导入数据 最新 = 读服务器最近一次导出"""
        await self._ensure_ready()
        if not self.plugin_config.get("enable_data_import", True):
            yield event.plain_result("数据导入功能未启用，请在插件配置中开启。")
            return
        user_id = self._user_id(event)
        body = event.message_str.strip().lstrip("/").strip()
        use_latest = body.startswith("导入数据") and (
            "最新" in body or "latest" in body.lower()
        )
        try:
            if use_latest:
                result = await self.mcc.import_user_data(user_id, use_latest_export=True)
            else:
                result = await self.mcc.import_user_data(user_id)
            lines = [
                f"✅ 导入完成：经期 {result.get('periods', 0)} 条，"
                f"每日状态 {result.get('daily', 0)} 条"
            ]
            errors = result.get("errors") or []
            if errors:
                show = errors[:3]
                lines.append("⚠️ 部分行跳过：" + "；".join(show))
                if len(errors) > 3:
                    lines.append(f"（另有 {len(errors) - 3} 条）")
            if result.get("periods", 0) == 0 and result.get("daily", 0) == 0 and not use_latest:
                lines.append(
                    "\n提示：请先把 /导出数据 的 JSON 粘贴到插件配置「JSON 备份导入」并保存；"
                    "或发送 /导入数据 最新 读取服务器上的导出文件"
                )
            yield event.plain_result("\n".join(lines))
        except Exception as e:
            logger.error(f"[MCC] Import failed: {e}")
            yield event.plain_result(f"导入失败：{e}")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message(self, event: AstrMessageEvent):
        """Silent intent capture on every message (4.20.1: use event_message_type, not on_message)."""
        await self._ensure_ready()
        if not self.plugin_config.get("enable_silent_capture", True):
            return
        user_id = self._user_id(event)
        message = event.message_str
        if not message or message.startswith("/"):
            return
        feedback = await self.mcc.process_incoming_message(user_id, message)
        if feedback:
            yield event.plain_result(feedback)

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest):
        """Inject dynamic context before LLM call."""
        await self._ensure_ready()
        user_id = self._user_id(event)
        message = event.message_str or ""
        blocks = await self.mcc.build_llm_context(user_id, message)
        extra_parts = getattr(req, "extra_user_content_parts", None)
        if extra_parts is None:
            logger.warning("[MCC] ProviderRequest.extra_user_content_parts not available")
            return
        for block in blocks:
            extra_parts.append(_make_text_part(block.content))
            logger.debug(f"[MCC] Injected prompt block: {block.tag}")

    async def terminate(self):
        logger.info("[MCC] Plugin terminated")
