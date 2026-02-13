"""Periodic alerts for new hosts discovered in network inventory."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from aiogram import Bot

from config.settings import settings
from bot.services.network_inventory import list_new_hosts, list_port_history, list_port_changes, upsert_hosts, update_ports, add_scan_run, list_excluded
from bot.services.network_scan import run_scan
from bot.handlers.network_management import SEGMENTS, _segment_label_for_ip, SCAN_STOP_EVENT, refresh_enrich_for_all
from bot.services.network_inventory import enrich_summary, count_hosts
from bot.utils.helpers import _esc

logger = logging.getLogger(__name__)


def _fmt_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


async def run_network_alerts(bot: Bot) -> None:
    """Post alerts about newly seen hosts every N minutes."""
    channel_id = settings.bot.tegridy_farms_channel_id
    if not channel_id:
        logger.info("Network alerts disabled: channel ID not set.")
        return

    interval = settings.net.alert_interval_minutes * 60
    window = settings.net.new_hosts_window_minutes * 60
    last_check = int(time.time()) - window

    while True:
        await asyncio.sleep(interval)
        now = int(time.time())
        try:
            rows = await list_new_hosts(last_check)
            if rows:
                lines = ["🆕 <b>Новые хосты в сети</b>", ""]
                for host, segment, first_seen in rows[:40]:
                    seg = segment or "?"
                    lines.append(f"<code>{_esc(host)}</code> — {seg} (с { _esc(_fmt_ts(first_seen)) })")
                if len(rows) > 40:
                    lines.append(f"... и ещё {len(rows) - 40}")
                await bot.send_message(channel_id, "\n".join(lines), parse_mode="HTML")

            # Port change alerts (last window)
            changes = await list_port_changes(last_check, limit=200)
            if changes:
                lines = ["🔔 <b>Изменения портов</b>", ""]
                for host, ports, ts in changes[:40]:
                    t = _fmt_ts(ts)
                    lines.append(f"<code>{_esc(host)}</code>: {ports} ({t})")
                if len(changes) > 40:
                    lines.append(f"... и ещё {len(changes) - 40}")
                await bot.send_message(channel_id, "\n".join(lines), parse_mode="HTML")
        except Exception as exc:
            logger.warning("Network alerts failed: %s", exc)
        last_check = now


def _port_service(port: int) -> str:
    return {
        20: "ftp-data",
        21: "ftp",
        22: "ssh",
        23: "telnet",
        25: "smtp",
        53: "dns",
        67: "dhcp",
        68: "dhcp",
        80: "http",
        88: "kerberos",
        110: "pop3",
        111: "rpc",
        123: "ntp",
        135: "rpc",
        139: "netbios",
        143: "imap",
        389: "ldap",
        443: "https",
        445: "smb",
        465: "smtps",
        587: "smtp",
        636: "ldaps",
        993: "imaps",
        995: "pop3s",
        1433: "mssql",
        1434: "mssql",
        1521: "oracle",
        2049: "nfs",
        2375: "docker",
        2376: "docker",
        3306: "mysql",
        3389: "rdp",
        5432: "postgres",
        5985: "winrm",
        5986: "winrm",
        6379: "redis",
        8080: "http-alt",
        8443: "https-alt",
        27017: "mongodb",
    }.get(port, "unknown")


def _format_ports(ports: list[str]) -> str:
    if not ports:
        return ""
    items = []
    for p in ports:
        try:
            num = int(p.split("/")[0])
        except Exception:
            num = None
        if num is None:
            items.append(p)
            continue
        service = _port_service(num)
        if service == "unknown":
            items.append(f"{p} ⚠️ неизвестно")
        else:
            items.append(f"{p}/{service}")
    return ", ".join(items)


def _scan_summary(parsed: dict[str, list[str]], limit: int = 20) -> str:
    if not parsed:
        return "<i>Открытых портов не найдено.</i>"
    lines = ["<b>Результаты (частично):</b>"]
    for i, (host, ports) in enumerate(parsed.items()):
        if i >= limit:
            lines.append(f"... и ещё {len(parsed) - limit}")
            break
        if ports:
            lines.append(f"<code>{_esc(host)}</code>: {_format_ports(ports)}")
        else:
            lines.append(f"<code>{_esc(host)}</code>")
    return "\n".join(lines)


async def run_network_autoscan(bot: Bot) -> None:
    """Run full network scan every 3 hours and post summary."""
    channel_id = settings.bot.tegridy_farms_channel_id
    if not channel_id:
        logger.info("Network autoscan disabled: channel ID not set.")
        return

    interval = 3 * 60 * 60
    while True:
        await asyncio.sleep(interval)
        try:
            if SCAN_STOP_EVENT.is_set():
                continue

            excluded = set(await list_excluded())
            for seg in SEGMENTS:
                if SCAN_STOP_EVENT.is_set():
                    break
                cidr = seg["cidr"]
                label = seg["label"]

                ok, raw, open_ports, up_hosts = await run_scan(cidr, mode="standard", speed="medium", discovery_only=False)
                if not ok:
                    await bot.send_message(channel_id, f"⚠️ Автоскан {label}: ошибка {raw}")
                    continue

                seen_hosts = set(up_hosts) | set(open_ports.keys())
                if seen_hosts:
                    grouped: dict[str, list[str]] = {}
                    for host in seen_hosts:
                        seg_label = _segment_label_for_ip(host) or label
                        grouped.setdefault(seg_label, []).append(host)
                    for seg_label, items in grouped.items():
                        await upsert_hosts(items, seg_label)

                for host, ports in open_ports.items():
                    await update_ports(host, ports)

                filtered = {h: p for h, p in open_ports.items() if h not in excluded}
                summary = _scan_summary(filtered)

                await add_scan_run(label, "autoscan", "medium", summary)
                await bot.send_message(
                    channel_id,
                    f"⏱️ <b>Автоскан</b>: {label} ({cidr})\n{summary}",
                    parse_mode="HTML",
                )
        except Exception as exc:
            logger.warning("Network autoscan failed: %s", exc)


async def run_network_enrich_refresh(bot: Bot) -> None:
    """Periodic enrichment refresh for host cards."""
    interval = settings.net.enrich_interval_minutes * 60
    limit = settings.net.enrich_batch_limit
    only_active = settings.net.enrich_only_active

    while True:
        await asyncio.sleep(interval)
        try:
            if SCAN_STOP_EVENT.is_set():
                continue
            await refresh_enrich_for_all(limit=limit, only_active=only_active)
        except Exception as exc:
            logger.warning("Network enrich refresh failed: %s", exc)


async def run_network_enrich_report(bot: Bot) -> None:
    """Periodic enrichment coverage report to channel."""
    channel_id = settings.bot.tegridy_farms_channel_id
    if not channel_id:
        return

    interval = settings.net.enrich_report_interval_minutes * 60
    while True:
        await asyncio.sleep(interval)
        try:
            total_hosts = await count_hosts()
            total, ad_cnt, glpi_cnt, vc_cnt, none_cnt = await enrich_summary()
            lines = ["🧩 <b>Отчёт об источниках</b>", ""]
            lines.append(f"Всего хостов: {total_hosts}")
            lines.append(f"В базе обогащения: {total}")
            lines.append(f"AD: {ad_cnt}")
            lines.append(f"GLPI: {glpi_cnt}")
            lines.append(f"vCenter: {vc_cnt}")
            lines.append(f"Нет данных: {none_cnt}")
            await bot.send_message(channel_id, "\n".join(lines), parse_mode="HTML")
        except Exception as exc:
            logger.warning("Network enrich report failed: %s", exc)

