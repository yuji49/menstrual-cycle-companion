"""
Standalone FastAPI server for Dashboard WebUI.
Run: python -m standalone.server
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from mcc.middleware import MiddlewareOrchestrator

try:
    from aiohttp import web
except ImportError:
    web = None  # type: ignore

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_CONFIG = {
    "enable_silent_capture": True,
    "custom_keywords": ["姨妈", "大姨妈", "特殊期", "来事了", "例假"],
    "semantic_threshold": 0.72,
    "health_check_disclaimer": "赛博会诊，仅供娱乐，请务必谨遵医嘱。",
    "enable_proactive_health_check": False,
    "variance_alert_threshold": 7.0,
    "enable_semantic_guard": True,
    "enable_pms_shield": True,
    "pms_days_before": 4,
    "enable_nsfw_lock": True,
    "nsfw_fallback_mode": "恒温抱睡、揉肚子、纯爱护理",
    "enable_multi_user": False,
    "enable_data_export": True,
}


async def _json_response(data: dict, status: int = 200) -> "web.Response":
    return web.Response(
        text=json.dumps(data, ensure_ascii=False, default=str),
        content_type="application/json",
        status=status,
    )


def create_app(data_dir: str | None = None) -> "web.Application":
    if web is None:
        raise RuntimeError("aiohttp is required: pip install aiohttp")

    data_dir = data_dir or os.path.join(os.getcwd(), "data", "mcc")
    mcc = MiddlewareOrchestrator(DEFAULT_CONFIG, data_dir, llm=None)
    app = web.Application()
    app["mcc"] = mcc
    app["initialized"] = False

    async def ensure_init(_app: web.Application) -> None:
        await mcc.initialize()
        _app["initialized"] = True

    app.on_startup.append(ensure_init)

    async def index(request: web.Request) -> web.Response:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return web.Response(text=html, content_type="text/html")

    async def overview(request: web.Request) -> web.Response:
        user_id = request.query.get("user_id", "default")
        data = await mcc.dashboard.get_overview(user_id)
        data["disclaimer"] = mcc.config.get(
            "health_check_disclaimer",
            "赛博会诊，仅供娱乐，请务必谨遵医嘱。",
        )
        return await _json_response(data)

    async def calendar(request: web.Request) -> web.Response:
        user_id = request.query.get("user_id", "default")
        year = int(request.query.get("year", date.today().year))
        month = int(request.query.get("month", date.today().month))
        data = await mcc.dashboard.get_calendar(user_id, year, month)
        return await _json_response(data)

    async def period_update(request: web.Request) -> web.Response:
        body = await request.json()
        user_id = body.get("user_id", "default")
        action = body.get("action", "")
        target = date.fromisoformat(body["date"]) if body.get("date") else None
        data = await mcc.dashboard.update_period(user_id, action, target)
        return await _json_response(data)

    async def daily_update(request: web.Request) -> web.Response:
        body = await request.json()
        user_id = body.pop("user_id", "default")
        data = await mcc.dashboard.update_daily_status(user_id, body)
        return await _json_response(data)

    async def preferences_update(request: web.Request) -> web.Response:
        body = await request.json()
        user_id = body.pop("user_id", "default")
        data = await mcc.dashboard.update_preferences(user_id, body)
        return await _json_response(data)

    async def export_user(request: web.Request) -> web.Response:
        user_id = request.query.get("user_id", "default")
        fmt = request.query.get("format", "json")
        try:
            from mcc.modules.export.service import ExportFormat
            content = await mcc.export_user_data(
                user_id,
                ExportFormat.JSON if fmt == "json" else ExportFormat.CSV,
            )
            return web.Response(
                text=content,
                content_type="application/json" if fmt == "json" else "text/csv",
            )
        except PermissionError as e:
            return await _json_response({"ok": False, "error": str(e)}, status=403)

    async def export_all(request: web.Request) -> web.Response:
        try:
            from mcc.modules.export.service import ExportFormat
            content = await mcc.export_all_data(ExportFormat.JSON)
            return web.Response(text=content, content_type="application/json")
        except PermissionError as e:
            return await _json_response({"ok": False, "error": str(e)}, status=403)

    app.router.add_get("/", index)
    app.router.add_get("/api/overview", overview)
    app.router.add_get("/api/calendar", calendar)
    app.router.add_post("/api/period", period_update)
    app.router.add_post("/api/daily", daily_update)
    app.router.add_post("/api/preferences", preferences_update)
    app.router.add_get("/api/export", export_user)
    app.router.add_get("/api/export/all", export_all)
    return app


def main() -> None:
    port = int(os.environ.get("MCC_PORT", "8765"))
    app = create_app()
    web.run_app(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
