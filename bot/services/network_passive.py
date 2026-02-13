"""Passive network inventory from ARP table."""

from __future__ import annotations

import asyncio
import re
import subprocess
from typing import List

_IP_RE = re.compile(r"\b10\.(?:\d{1,3}\.){2}\d{1,3}\b")


def _get_arp_hosts() -> List[str]:
    try:
        result = subprocess.run(["arp", "-a"], capture_output=True, text=True, check=False)
    except Exception:
        return []

    hosts = set()
    for line in result.stdout.splitlines():
        for m in _IP_RE.findall(line):
            hosts.add(m)
    return sorted(hosts)


async def get_arp_hosts() -> List[str]:
    return await asyncio.to_thread(_get_arp_hosts)
