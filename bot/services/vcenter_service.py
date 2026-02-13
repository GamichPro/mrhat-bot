"""
VMware vCenter service using pyVmomi.

Provides datacenter navigation, VM listing, and power management
with persistent connection and automatic reconnect.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import ssl
import time
from typing import Any, Optional

from pyVim.connect import SmartConnect, Disconnect
from pyVmomi import vim

from bot.models.schemas import OperationResult
from config.settings import settings

logger = logging.getLogger(__name__)


class VCenterService:
    """VMware vCenter management via pyVmomi."""

    def __init__(self) -> None:
        self._si: Optional[vim.ServiceInstance] = None
        self._server = settings.vcenter.server
        self._user = settings.vcenter.user
        self._password = settings.vcenter.password

    # ── Connection management ────────────────────────────────────

    def _connect(self) -> vim.ServiceInstance:
        context = ssl._create_unverified_context()
        si = SmartConnect(
            host=self._server,
            user=self._user,
            pwd=self._password,
            sslContext=context,
        )
        logger.info("Connected to vCenter %s", self._server)
        return si

    def _ensure_connected(self) -> vim.ServiceInstance:
        if self._si is not None:
            try:
                self._si.CurrentTime()
                return self._si
            except Exception:
                logger.warning("vCenter connection lost, reconnecting...")
                try:
                    Disconnect(self._si)
                except Exception:
                    pass
                self._si = None
        self._si = self._connect()
        return self._si

    def _get_vm_by_name(self, si: vim.ServiceInstance, name: str) -> Optional[vim.VirtualMachine]:
        content = si.RetrieveContent()
        container = content.viewManager.CreateContainerView(
            content.rootFolder, [vim.VirtualMachine], True,
        )
        try:
            for vm in container.view:
                if vm.name == name:
                    return vm
        finally:
            container.Destroy()
        return None

    def _wait_for_task(self, task: vim.Task) -> None:
        while task.info.state in (vim.TaskInfo.State.running, vim.TaskInfo.State.queued):
            time.sleep(0.5)
        if task.info.state == vim.TaskInfo.State.error:
            raise RuntimeError(str(task.info.error))

    # ── Datacenter hierarchy ─────────────────────────────────────

    def _get_datacenters_sync(self) -> tuple[Optional[list[dict]], Optional[str]]:
        try:
            si = self._ensure_connected()
            content = si.RetrieveContent()
            dcs = []
            for child in content.rootFolder.childEntity:
                if isinstance(child, vim.Datacenter):
                    dcs.append({"Name": child.name})
            return dcs, None
        except Exception as e:
            logger.exception("Failed to get datacenters")
            self._si = None
            return None, str(e)

    async def get_datacenters(self) -> tuple[Optional[list[dict]], Optional[str]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._get_datacenters_sync)

    def _get_dc_hosts_sync(self, dc_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        try:
            si = self._ensure_connected()
            content = si.RetrieveContent()
            dc = None
            for child in content.rootFolder.childEntity:
                if isinstance(child, vim.Datacenter) and child.name == dc_name:
                    dc = child
                    break
            if not dc:
                return None, f"Datacenter '{dc_name}' not found"

            hosts: list[dict] = []
            self._collect_hosts(dc.hostFolder, hosts)
            return hosts, None
        except Exception as e:
            logger.exception("Failed to get hosts for DC %s", dc_name)
            self._si = None
            return None, str(e)

    def _collect_hosts(self, folder: Any, result: list[dict]) -> None:
        for child in folder.childEntity:
            if isinstance(child, vim.ClusterComputeResource):
                for host in child.host:
                    result.append({
                        "Name": host.name,
                        "Cluster": child.name,
                        "ConnectionState": str(host.runtime.connectionState),
                        "PowerState": str(host.runtime.powerState),
                    })
            elif isinstance(child, vim.ComputeResource):
                for host in child.host:
                    result.append({
                        "Name": host.name,
                        "Cluster": "",
                        "ConnectionState": str(host.runtime.connectionState),
                        "PowerState": str(host.runtime.powerState),
                    })
            elif isinstance(child, vim.Folder):
                self._collect_hosts(child, result)

    async def get_dc_hosts(self, dc_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(self._get_dc_hosts_sync, dc_name))

    def _get_host_vms_sync(self, host_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        try:
            si = self._ensure_connected()
            content = si.RetrieveContent()
            container = content.viewManager.CreateContainerView(
                content.rootFolder, [vim.HostSystem], True,
            )
            target_host = None
            try:
                for h in container.view:
                    if h.name == host_name:
                        target_host = h
                        break
            finally:
                container.Destroy()

            if not target_host:
                return None, f"Host '{host_name}' not found"

            vms_list = []
            for vm in target_host.vm:
                summary = vm.summary
                config = summary.config
                runtime = summary.runtime
                storage = summary.storage
                used_gb = round((storage.committed or 0) / (1024 ** 3), 1) if storage else 0.0

                state_map = {"poweredOn": "PoweredOn", "poweredOff": "PoweredOff", "suspended": "Suspended"}
                power = state_map.get(str(runtime.powerState), str(runtime.powerState))

                vms_list.append({
                    "Name": vm.name,
                    "PowerState": power,
                    "NumCPU": config.numCpu,
                    "MemoryGB": round((config.memorySizeMB or 0) / 1024, 1),
                    "UsedSpaceGB": used_gb,
                    "GuestOS": config.guestId or "",
                    "VMHost": host_name,
                    "Notes": config.annotation or "",
                })

            return vms_list, None
        except Exception as e:
            logger.exception("Failed to get VMs for host %s", host_name)
            self._si = None
            return None, str(e)

    async def get_host_vms(self, host_name: str) -> tuple[Optional[list[dict]], Optional[str]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(self._get_host_vms_sync, host_name))

    # ── VM listing (all) ─────────────────────────────────────────

    def _get_vms_sync(self, query: str = "") -> tuple[Optional[dict], Optional[str]]:
        try:
            si = self._ensure_connected()
            content = si.RetrieveContent()
            container = content.viewManager.CreateContainerView(
                content.rootFolder, [vim.VirtualMachine], True,
            )
            vms_list = []
            state_map = {"poweredOn": "PoweredOn", "poweredOff": "PoweredOff", "suspended": "Suspended"}
            try:
                for vm in container.view:
                    if query and query.lower() not in vm.name.lower():
                        continue
                    summary = vm.summary
                    config = summary.config
                    runtime = summary.runtime
                    storage = summary.storage
                    used_gb = round((storage.committed or 0) / (1024 ** 3), 1) if storage else 0.0
                    host_name = runtime.host.name if runtime.host else ""
                    power = state_map.get(str(runtime.powerState), str(runtime.powerState))
                    vms_list.append({
                        "Name": vm.name,
                        "PowerState": power,
                        "NumCPU": config.numCpu,
                        "MemoryGB": round((config.memorySizeMB or 0) / 1024, 1),
                        "UsedSpaceGB": used_gb,
                        "GuestOS": config.guestId or "",
                        "VMHost": host_name,
                        "Notes": config.annotation or "",
                    })
                    if len(vms_list) >= 100:
                        break
            finally:
                container.Destroy()
            return {"VMs": vms_list, "Count": len(vms_list)}, None
        except Exception as e:
            logger.exception("Failed to get VMs from vCenter")
            self._si = None
            return None, str(e)

    async def get_vms(self, query: str = "") -> tuple[Optional[dict], Optional[str]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(self._get_vms_sync, query))

    # ── Power management ─────────────────────────────────────────

    def _vm_power_sync(self, vm_name: str, action: str) -> OperationResult:
        try:
            si = self._ensure_connected()
            vm = self._get_vm_by_name(si, vm_name)
            if not vm:
                return OperationResult(success=False, error=f"VM '{vm_name}' not found")

            power_state = str(vm.runtime.powerState)
            state_map = {"poweredOn": "PoweredOn", "poweredOff": "PoweredOff", "suspended": "Suspended"}

            if action == "start":
                if power_state == "poweredOn":
                    return OperationResult(success=False, error=f"VM '{vm_name}' already powered on")
                task = vm.PowerOnVM_Task()
                self._wait_for_task(task)
            elif action == "stop":
                if power_state == "poweredOff":
                    return OperationResult(success=False, error=f"VM '{vm_name}' already powered off")
                task = vm.PowerOffVM_Task()
                self._wait_for_task(task)
            elif action == "restart":
                if power_state == "poweredOff":
                    return OperationResult(success=False, error=f"VM '{vm_name}' is off, cannot restart")
                vm.RebootGuest()
            elif action == "shutdown":
                if power_state == "poweredOff":
                    return OperationResult(success=False, error=f"VM '{vm_name}' already powered off")
                vm.ShutdownGuest()
            else:
                return OperationResult(success=False, error=f"Unknown action: {action}")

            # Short delay to let state update for hard actions
            if action in ("start", "stop"):
                time.sleep(1)

            new_state = state_map.get(str(vm.runtime.powerState), str(vm.runtime.powerState))
            return OperationResult(
                success=True,
                data={"VMName": vm_name, "Action": action, "NewState": new_state},
            )
        except Exception as e:
            logger.exception("VM power action failed: %s %s", vm_name, action)
            self._si = None
            return OperationResult(success=False, error=str(e))

    async def vm_power(self, vm_name: str, action: str) -> OperationResult:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, functools.partial(self._vm_power_sync, vm_name, action))
