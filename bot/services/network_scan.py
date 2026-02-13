"""Network scanning helpers using nmap."""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)


def _nmap_path() -> str | None:
    return shutil.which("nmap")


def _masscan_path() -> str | None:
    return shutil.which("masscan")


def _speed_flag(speed: str) -> str:
    mapping = {
        "gentle": "-T2",
        "medium": "-T3",
        "aggressive": "-T4",
    }
    return mapping.get(speed, "-T3")


def _masscan_rate(speed: str) -> str:
    mapping = {
        "gentle": "1000",
        "medium": "5000",
        "aggressive": "10000",
    }
    return mapping.get(speed, "5000")


def _parse_grepable(output: str) -> Tuple[Dict[str, List[str]], List[str]]:
    """Parse nmap -oG output into ({host: [ports]}, up_hosts)."""
    results: Dict[str, List[str]] = {}
    up_hosts: List[str] = []
    for line in output.splitlines():
        if not line.startswith("Host:"):
            continue
        host = line.split()[1]
        if "Status: Up" in line:
            up_hosts.append(host)
        if "Ports:" not in line:
            continue
        parts = line.split("Ports:", 1)
        ports_part = parts[1]
        ports: List[str] = []
        for p in ports_part.split(","):
            p = p.strip()
            if not p:
                continue
            seg = p.split("/")
            if len(seg) >= 2 and seg[1] == "open":
                ports.append(seg[0])
        if ports:
            results[host] = ports
    return results, up_hosts


def _parse_masscan(output: str) -> Tuple[Dict[str, List[str]], List[str]]:
    """Parse masscan -oL output into ({host: [ports]}, up_hosts)."""
    results: Dict[str, List[str]] = {}
    up_hosts: List[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # open tcp 80 10.0.0.1 1700000000
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[0] != "open":
            continue
        port = parts[2]
        host = parts[3]
        results.setdefault(host, []).append(port)
        if host not in up_hosts:
            up_hosts.append(host)
    return results, up_hosts


async def run_scan(
    target: str,
    mode: str = "standard",
    speed: str = "medium",
    discovery_only: bool = False,
) -> Tuple[bool, str, Dict[str, List[str]], List[str]]:
    """Run nmap scan. Returns (success, raw_output, open_ports, up_hosts)."""
    nmap = _nmap_path()
    if not nmap:
        return False, "nmap not found", {}, []

    cmd = [nmap, _speed_flag(speed), "-oG", "-"]

    if discovery_only:
        cmd += ["-sn", target]
    else:
        if mode == "standard":
            cmd += ["-sT", "--top-ports", "1000", target]
        elif mode == "fast":
            cmd += ["-sT", "--top-ports", "200", target]
        elif mode == "all":
            cmd += ["-sT", "-p-", "-sV", "--version-light", target]
        else:  # deep
            cmd += ["-sT", "-p-", target]

    logger.info("nmap cmd: %s", " ".join(cmd))

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
    except Exception as exc:
        logger.warning("nmap failed: %s", exc)
        return False, str(exc), {}, []

    output = (stdout or b"").decode("utf-8", errors="replace")
    if proc.returncode != 0:
        err = (stderr or b"").decode("utf-8", errors="replace")
        return False, err or "nmap failed", {}, []

    open_ports, up_hosts = _parse_grepable(output)
    return True, output, open_ports, up_hosts


async def run_masscan(
    target: str,
    speed: str = "medium",
    ports: str = "22,80,443,445,3389,161",
) -> Tuple[bool, str, Dict[str, List[str]], List[str]]:
    """Run masscan on common ports."""
    masscan = _masscan_path()
    if not masscan:
        return False, "masscan not found", {}, []

    cmd = [
        masscan,
        target,
        "-p", ports,
        "--rate", _masscan_rate(speed),
        "-oL", "-",
    ]

    logger.info("masscan cmd: %s", " ".join(cmd))

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
    except Exception as exc:
        logger.warning("masscan failed: %s", exc)
        return False, str(exc), {}, []

    output = (stdout or b"").decode("utf-8", errors="replace")
    if proc.returncode != 0:
        err = (stderr or b"").decode("utf-8", errors="replace")
        return False, err or "masscan failed", {}, []

    open_ports, up_hosts = _parse_masscan(output)
    return True, output, open_ports, up_hosts
