"""
WebApp API routes for GLPI ticket management Mini App.

All endpoints require Telegram initData authorization via
Authorization: tma <initData> header.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web
from aiogram import Bot

from bot.services.glpi_service import GLPIService
from bot.services.glpi_assignments import (
    store,
    CHARACTER_USER_IDS,
    CHARACTER_HANDLES,
    add_watcher,
    remove_watcher,
    is_watching,
    get_watchers,
    get_ticket_history,
    record_history,
    announce_assignment,
    notify_assignee_dm,
    broadcast_new_ticket,
    persist_assignment,
    announce_comment,
    announce_status,
)
from bot.services.audit_log import log_user_action
from bot.webapp.auth import validate_init_data
from bot.webapp.schemas import (
    CreateTicketRequest,
    AssignTicketRequest,
    UpdateStatusRequest,
    AddFollowupRequest,
)
from config.settings import settings

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"

# ── Status / Priority maps ──────────────────────────────────────

STATUS_NAMES = {
    1: "Новая", 2: "В работе", 3: "Запланирована",
    4: "Ожидание", 5: "Решена", 6: "Закрыта",
}
PRIORITY_NAMES = {
    1: "Очень низкий", 2: "Низкий", 3: "Средний",
    4: "Высокий", 5: "Очень высокий", 6: "Критический",
}


def _format_age(date_str: str) -> str:
    if not date_str:
        return ""
    try:
        created = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - created
        days = delta.days
        hours = delta.seconds // 3600
        if days > 0:
            return f"{days}д {hours}ч"
        if hours > 0:
            mins = (delta.seconds % 3600) // 60
            return f"{hours}ч {mins}м"
        mins = delta.seconds // 60
        return f"{mins}м"
    except Exception:
        return ""


# ── Auth middleware ───────────────────────────────────────────────

@web.middleware
async def auth_middleware(request: web.Request, handler):
    """Validate Telegram WebApp initData on /api/ requests."""
    if not request.path.startswith("/api/"):
        return await handler(request)

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("tma "):
        return web.json_response({"error": "Unauthorized"}, status=401)

    init_data = auth_header[4:]
    user_data = validate_init_data(init_data, settings.bot.token)
    if not user_data:
        return web.json_response({"error": "Invalid initData"}, status=401)

    user_id = user_data["user_id"]
    if not settings.is_allowed_user(user_id) and not settings.is_superadmin(user_id):
        return web.json_response({"error": "Forbidden"}, status=403)

    request["user"] = user_data
    return await handler(request)


# ── CORS middleware ──────────────────────────────────────────────

@web.middleware
async def cors_middleware(request: web.Request, handler):
    """Handle CORS for Telegram Mini App."""
    if request.method == "OPTIONS":
        resp = web.Response(status=204)
    else:
        resp = await handler(request)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    return resp


# ── API Handlers ─────────────────────────────────────────────────

async def api_stats(request: web.Request) -> web.Response:
    """GET /api/stats — dashboard statistics."""
    glpi: GLPIService = request.app["glpi"]

    tickets, error = await glpi.get_tickets(status="all", limit=200)
    if error:
        return web.json_response({"error": error}, status=500)

    tickets = tickets or []
    total = len(tickets)
    unassigned = 0
    by_status: dict[int, int] = {}
    by_priority: dict[int, int] = {}
    by_assignee: dict[str, int] = {}

    for t in tickets:
        tid = t.get("id")
        st = t.get("status", 1)
        pr = t.get("priority", 3)
        by_status[st] = by_status.get(st, 0) + 1
        by_priority[pr] = by_priority.get(pr, 0) + 1

        assn = store.get(tid)
        if assn:
            name = assn["assignee"]
            by_assignee[name] = by_assignee.get(name, 0) + 1
        else:
            unassigned += 1

    return web.json_response({
        "total_active": total,
        "unassigned": unassigned,
        "by_status": {str(k): v for k, v in by_status.items()},
        "by_priority": {str(k): v for k, v in by_priority.items()},
        "by_assignee": [
            {"name": n, "handle": CHARACTER_HANDLES.get(n, ""), "count": c}
            for n, c in sorted(by_assignee.items(), key=lambda x: -x[1])
        ],
    })


async def api_tickets(request: web.Request) -> web.Response:
    """GET /api/tickets — list tickets with filters."""
    glpi: GLPIService = request.app["glpi"]
    user_id = request["user"]["user_id"]

    status_filter = request.query.get("status", "all")
    priority_filter = request.query.get("priority", "")
    assignee_filter = request.query.get("assignee", "")
    search = request.query.get("search", "").lower()
    page = max(1, int(request.query.get("page", "1")))
    limit = min(50, max(1, int(request.query.get("limit", "20"))))

    tickets, error = await glpi.get_tickets(status=status_filter, limit=200)
    if error:
        return web.json_response({"error": error}, status=500)

    result = []
    for t in (tickets or []):
        tid = t.get("id")

        # Priority filter
        if priority_filter and str(t.get("priority", 3)) != priority_filter:
            continue

        # Assignee filter
        assn = store.get(tid)
        if assignee_filter == "__none__":
            if assn:
                continue
        elif assignee_filter and (not assn or assn["assignee"] != assignee_filter):
            continue

        # Search filter
        if search and search not in t.get("name", "").lower():
            continue

        result.append({
            "id": tid,
            "name": t.get("name", ""),
            "status": t.get("status", 1),
            "status_name": STATUS_NAMES.get(t.get("status", 1), "?"),
            "priority": t.get("priority", 3),
            "priority_name": PRIORITY_NAMES.get(t.get("priority", 3), "?"),
            "date": t.get("date", ""),
            "date_mod": t.get("date_mod", ""),
            "age": _format_age(t.get("date", "")),
            "assignee": {
                "name": assn["assignee"],
                "handle": assn.get("assignee_handle", ""),
            } if assn else None,
        })

    total = len(result)
    pages = max(1, (total + limit - 1) // limit)
    start = (page - 1) * limit

    return web.json_response({
        "tickets": result[start:start + limit],
        "total": total,
        "page": page,
        "pages": pages,
    })


async def api_ticket_detail(request: web.Request) -> web.Response:
    """GET /api/tickets/{id} — single ticket with history."""
    glpi: GLPIService = request.app["glpi"]
    user_id = request["user"]["user_id"]
    ticket_id = int(request.match_info["id"])

    ticket, error = await glpi.get_ticket(ticket_id)
    if error or not ticket:
        return web.json_response({"error": error or "Not found"}, status=404)

    assn = store.get(ticket_id)
    watchers = await get_watchers(ticket_id)
    watching = await is_watching(ticket_id, user_id)
    history = await get_ticket_history(ticket_id, limit=30)

    return web.json_response({
        "id": ticket_id,
        "name": ticket.get("name", ""),
        "content": ticket.get("content", ""),
        "status": ticket.get("status", 1),
        "status_name": STATUS_NAMES.get(ticket.get("status", 1), "?"),
        "priority": ticket.get("priority", 3),
        "priority_name": PRIORITY_NAMES.get(ticket.get("priority", 3), "?"),
        "date": ticket.get("date", ""),
        "date_mod": ticket.get("date_mod", ""),
        "age": _format_age(ticket.get("date", "")),
        "assignee": {
            "name": assn["assignee"],
            "handle": assn.get("assignee_handle", ""),
        } if assn else None,
        "watchers": [{"user_id": uid, "name": name} for uid, name in watchers],
        "is_watching": watching,
        "history": history,
    })


async def api_create_ticket(request: web.Request) -> web.Response:
    """POST /api/tickets — create ticket."""
    glpi: GLPIService = request.app["glpi"]
    bot: Bot = request.app["bot"]
    user = request["user"]

    try:
        data = await request.json()
        req = CreateTicketRequest(**data)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)

    ticket_id, error = await glpi.create_ticket(
        name=req.name,
        content=req.content or req.name,
        priority=req.priority,
        urgency=req.urgency,
        ticket_type=1,
    )
    if error or not ticket_id:
        return web.json_response({"error": error or "Failed"}, status=500)

    await record_history(ticket_id, f"Создана через WebApp ({user['first_name']})")
    await log_user_action(
        user["user_id"], user["first_name"],
        "webapp_create_ticket", f"ticket={ticket_id} name={req.name[:50]}",
        True, None, None,
    )

    # Assign if specified
    if req.assignee:
        uid = CHARACTER_USER_IDS.get(req.assignee)
        store.assign(ticket_id, req.assignee, req.name, user["first_name"], uid)
        await persist_assignment(ticket_id, req.assignee, req.name, user["first_name"], uid)
        await record_history(ticket_id, f"Назначен: {req.assignee}")
        await announce_assignment(bot, ticket_id, req.name, req.content or req.name, req.assignee, user["first_name"])
        await notify_assignee_dm(bot, ticket_id, req.name, req.content or req.name, req.assignee)

    # Broadcast
    if req.notify_all:
        await broadcast_new_ticket(bot, ticket_id, req.name, req.content or req.name, PRIORITY_NAMES.get(req.priority, "Средний"))

    return web.json_response({"success": True, "ticket_id": ticket_id})


async def api_assign_ticket(request: web.Request) -> web.Response:
    """POST /api/tickets/{id}/assign — assign ticket."""
    glpi: GLPIService = request.app["glpi"]
    bot: Bot = request.app["bot"]
    user = request["user"]
    ticket_id = int(request.match_info["id"])

    try:
        data = await request.json()
        req = AssignTicketRequest(**data)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)

    ticket, error = await glpi.get_ticket(ticket_id)
    if error:
        return web.json_response({"error": error}, status=404)

    uid = CHARACTER_USER_IDS.get(req.assignee)
    store.assign(ticket_id, req.assignee, ticket.get("name", ""), user["first_name"], uid)
    await persist_assignment(ticket_id, req.assignee, ticket.get("name", ""), user["first_name"], uid)
    await record_history(ticket_id, f"Назначен: {req.assignee} (WebApp)")
    await announce_assignment(bot, ticket_id, ticket.get("name", ""), ticket.get("content", ""), req.assignee, user["first_name"])

    if req.notify_dm:
        await notify_assignee_dm(bot, ticket_id, ticket.get("name", ""), ticket.get("content", ""), req.assignee)

    return web.json_response({"success": True})


async def api_update_status(request: web.Request) -> web.Response:
    """PATCH /api/tickets/{id}/status — change status."""
    glpi: GLPIService = request.app["glpi"]
    bot: Bot = request.app["bot"]
    user = request["user"]
    ticket_id = int(request.match_info["id"])

    try:
        data = await request.json()
        req = UpdateStatusRequest(**data)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)

    success, error = await glpi.update_ticket(ticket_id, {"status": req.status})
    if error:
        return web.json_response({"error": error}, status=500)

    if req.comment:
        await glpi.add_ticket_followup(ticket_id, req.comment)

    status_name = STATUS_NAMES.get(req.status, "?")
    await record_history(ticket_id, f"Статус: {status_name} (WebApp, {user['first_name']})")

    # Announce
    ticket, _ = await glpi.get_ticket(ticket_id)
    if ticket:
        await announce_status(bot, ticket_id, ticket.get("name", ""), user["first_name"], status_name)

    return web.json_response({"success": True})


async def api_add_followup(request: web.Request) -> web.Response:
    """POST /api/tickets/{id}/followup — add comment."""
    glpi: GLPIService = request.app["glpi"]
    bot: Bot = request.app["bot"]
    user = request["user"]
    ticket_id = int(request.match_info["id"])

    try:
        data = await request.json()
        req = AddFollowupRequest(**data)
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=400)

    success, error = await glpi.add_ticket_followup(ticket_id, req.content)
    if error:
        return web.json_response({"error": error}, status=500)

    ticket, _ = await glpi.get_ticket(ticket_id)
    if ticket:
        await announce_comment(bot, ticket_id, ticket.get("name", ""), user["first_name"], req.content)
    await record_history(ticket_id, f"Комментарий (WebApp): {req.content[:50]}")

    return web.json_response({"success": True})


async def api_watch(request: web.Request) -> web.Response:
    """POST /api/tickets/{id}/watch — toggle watch."""
    user = request["user"]
    ticket_id = int(request.match_info["id"])

    watching = await is_watching(ticket_id, user["user_id"])
    if watching:
        await remove_watcher(ticket_id, user["user_id"])
    else:
        await add_watcher(ticket_id, user["user_id"], user["first_name"])

    return web.json_response({"is_watching": not watching})


async def api_team(request: web.Request) -> web.Response:
    """GET /api/team — team members with load."""
    members = []
    for name, handle in CHARACTER_HANDLES.items():
        count = sum(
            1 for assn in store._assignments.values()
            if assn["assignee"] == name
        )
        members.append({
            "name": name,
            "handle": handle,
            "user_id": CHARACTER_USER_IDS.get(name, 0),
            "active_tickets": count,
        })
    return web.json_response({"members": members})


# ── Static file serving ──────────────────────────────────────────

async def serve_index(request: web.Request) -> web.Response:
    """Serve index.html for /webapp and /webapp/."""
    index = STATIC_DIR / "index.html"
    if index.exists():
        return web.FileResponse(index)
    return web.Response(text="Not found", status=404)


# ── Route setup ──────────────────────────────────────────────────

async def setup_webapp_routes(app: web.Application, bot: Bot) -> None:
    """Mount all WebApp routes on the aiohttp application."""
    app["bot"] = bot
    app["glpi"] = GLPIService()

    app.middlewares.insert(0, cors_middleware)
    app.middlewares.append(auth_middleware)

    # API
    app.router.add_get("/api/stats", api_stats)
    app.router.add_get("/api/tickets", api_tickets)
    app.router.add_get("/api/tickets/{id}", api_ticket_detail)
    app.router.add_post("/api/tickets", api_create_ticket)
    app.router.add_post("/api/tickets/{id}/assign", api_assign_ticket)
    app.router.add_patch("/api/tickets/{id}/status", api_update_status)
    app.router.add_post("/api/tickets/{id}/followup", api_add_followup)
    app.router.add_post("/api/tickets/{id}/watch", api_watch)
    app.router.add_get("/api/team", api_team)

    # Static
    app.router.add_get("/webapp", serve_index)
    app.router.add_get("/webapp/", serve_index)
    if STATIC_DIR.exists():
        app.router.add_static("/webapp/static", STATIC_DIR, name="webapp_static")

    logger.info("WebApp routes mounted: /api/* + /webapp/")
