"""Printer monitoring: periodic alerts for offline printers and long queues."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Dict, List, Tuple

from aiogram import Bot

from config.settings import DOMAINS, settings
from bot.services.ad_service import ADService
from bot.utils.helpers import _esc

logger = logging.getLogger(__name__)

ad = ADService()


def _filter_print_servers(servers: List[dict]) -> List[str]:
    result: List[str] = []
    for s in servers:
        name_raw = s.get("Name") or ""
        name = name_raw.lower()
        desc = (s.get("Description") or "").lower()
        if any(k in name for k in ("print", "prt", "prn", "spool")) or any(
            k in desc for k in ("print", "printer", "принтер", "печать")
        ):
            if name_raw:
                result.append(name_raw)
    return result


async def _get_print_servers_with_domain(domain: str) -> Tuple[List[str], Dict[str, str]]:
    if settings.print.servers_list:
        servers = settings.print.servers_list
        if domain != "all":
            return servers, {s: domain for s in servers}
        return servers, {s: "" for s in servers}

    domains = [domain] if domain != "all" else list(DOMAINS.keys())
    result: List[str] = []
    mapping: Dict[str, str] = {}
    seen: set[str] = set()

    for d in domains:
        data, error = await ad.get_servers(server=d)
        if error or data is None:
            continue
        servers = _filter_print_servers(data.get("Servers", []))
        for name in servers:
            if name not in seen:
                seen.add(name)
                result.append(name)
                mapping[name] = d

    return result, mapping


def _fmt_domain(domain: str | None) -> str:
    if not domain:
        return ""
    if domain in DOMAINS:
        return f"{DOMAINS[domain]['label']} ({domain})"
    return domain


async def run_printer_alerts(bot: Bot) -> None:
    """Send periodic alerts about offline printers or long queues."""
    channel_id = settings.bot.tegridy_farms_channel_id
    if not channel_id:
        logger.info("Printer alerts disabled: channel ID not set.")
        return

    interval = settings.print.alert_interval_minutes * 60
    threshold = settings.print.alert_job_threshold
    cooldown = settings.print.alert_cooldown_minutes * 60

    last_alert: Dict[str, float] = {}

    while True:
        await asyncio.sleep(interval)
        try:
            servers, mapping = await _get_print_servers_with_domain("all")
        except Exception as exc:
            logger.warning("Printer alert: failed to resolve servers: %s", exc)
            continue

        for server in servers:
            try:
                printers_data, error = await ad.get_printers(server)
            except Exception as exc:
                logger.warning("Printer alert: get_printers failed for %s: %s", server, exc)
                continue

            if error or printers_data is None:
                key = f"server_error:{server}"
                if time.time() - last_alert.get(key, 0) > cooldown:
                    last_alert[key] = time.time()
                    domain = mapping.get(server, "")
                    text = (
                        "⚠️ <b>Печать: ошибка запроса</b>\n"
                        f"Сервер: <code>{_esc(server)}</code>\n"
                    )
                    if domain:
                        text += f"Домен: <code>{_esc(_fmt_domain(domain))}</code>\n"
                    text += f"Ошибка: {_esc(error or 'Unknown error')}"
                    await bot.send_message(channel_id, text, parse_mode="HTML")
                continue

            printers = printers_data.get("Printers", [])
            offline = [p for p in printers if p.get("WorkOffline")]
            heavy = [p for p in printers if int(p.get("Jobs", 0) or 0) >= threshold]

            for p in offline:
                name = p.get("Name") or "?"
                key = f"offline:{server}:{name}"
                if time.time() - last_alert.get(key, 0) <= cooldown:
                    continue
                last_alert[key] = time.time()
                domain = mapping.get(server, "")
                text = (
                    "🛑 <b>Принтер OFFLINE</b>\n"
                    f"Сервер: <code>{_esc(server)}</code>\n"
                    f"Принтер: <code>{_esc(name)}</code>\n"
                )
                if domain:
                    text += f"Домен: <code>{_esc(_fmt_domain(domain))}</code>\n"
                await bot.send_message(channel_id, text, parse_mode="HTML")

            for p in heavy:
                name = p.get("Name") or "?"
                jobs = int(p.get("Jobs", 0) or 0)
                key = f"queue:{server}:{name}"
                if time.time() - last_alert.get(key, 0) <= cooldown:
                    continue
                last_alert[key] = time.time()
                domain = mapping.get(server, "")
                text = (
                    "⚠️ <b>Очередь печати растёт</b>\n"
                    f"Сервер: <code>{_esc(server)}</code>\n"
                    f"Принтер: <code>{_esc(name)}</code>\n"
                    f"Jobs: <b>{jobs}</b>\n"
                )
                if domain:
                    text += f"Домен: <code>{_esc(_fmt_domain(domain))}</code>\n"
                await bot.send_message(channel_id, text, parse_mode="HTML")

        logger.info("Printer alerts cycle completed (%d servers).", len(servers))
