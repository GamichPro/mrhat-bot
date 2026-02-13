"""
VMware vCenter operations.

This service wraps VCenterService to keep ADService slim.
"""

from __future__ import annotations

from typing import Optional

from bot.models.schemas import OperationResult
from bot.services.vcenter_service import VCenterService


class ADVmwareService:
    """vCenter operations for VMware integration."""

    def __init__(self, vcenter: VCenterService | None = None) -> None:
        self._vcenter = vcenter or VCenterService()

    async def get_datacenters(self) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vcenter.get_datacenters()

    async def get_dc_hosts(self, dc_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vcenter.get_dc_hosts(dc_name)

    async def get_host_vms(self, host_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        return await self._vcenter.get_host_vms(host_name)

    async def get_vms(self, query: str = "") -> tuple[Optional[dict], Optional[str]]:
        return await self._vcenter.get_vms(query)

    async def vm_power(self, vm_name: str, action: str) -> OperationResult:
        return await self._vcenter.vm_power(vm_name, action)
