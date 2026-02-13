"""
GLPI REST API client for tickets, projects, and knowledge base.

Uses GLPI API with session token authentication.
"""

from __future__ import annotations

import logging
import ssl
from typing import Any, Optional

import aiohttp

from config.settings import settings
from bot.utils.cache import cached, invalidate_cache

logger = logging.getLogger(__name__)


async def _invalidate_glpi_cache() -> None:
    """Invalidate cached GLPI read operations."""
    await invalidate_cache("bot.services.glpi_service.GLPIService.")


class GLPIService:
    """Async client for GLPI REST API with persistent connection pooling."""

    def __init__(self) -> None:
        self._base_url = settings.glpi.url.rstrip("/")
        self._api_url = f"{self._base_url}/apirest.php"
        self._user = settings.glpi.user
        self._password = settings.glpi.password
        self._app_token = settings.glpi.app_token
        self._session_token: str | None = None
        self._http: aiohttp.ClientSession | None = None
        self._ssl: ssl.SSLContext | None = None

    def _ssl_context(self) -> ssl.SSLContext:
        """Return cached SSL context."""
        if self._ssl is None:
            if settings.glpi.verify_ssl:
                self._ssl = ssl.create_default_context()
            else:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                self._ssl = ctx
        return self._ssl

    async def _get_http(self) -> aiohttp.ClientSession:
        """Return persistent aiohttp session (reuses TCP+TLS connections)."""
        if self._http is None or self._http.closed:
            timeout = aiohttp.ClientTimeout(total=30, connect=10)
            connector = aiohttp.TCPConnector(
                limit=4,
                ssl=self._ssl_context(),
                keepalive_timeout=120,
            )
            self._http = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
            )
        return self._http

    def _common_headers(self) -> dict[str, str]:
        """Headers included in every request (app_token)."""
        headers: dict[str, str] = {}
        if self._app_token:
            headers["App-Token"] = self._app_token
        return headers

    async def _init_session(self) -> str:
        """Get a session token from GLPI API."""
        http = await self._get_http()
        auth = aiohttp.BasicAuth(self._user, self._password)
        async with http.get(
            f"{self._api_url}/initSession",
            auth=auth,
            headers=self._common_headers(),
        ) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"GLPI auth failed ({resp.status}): {text[:200]}")
            data = await resp.json()
            token = data.get("session_token", "")
            if not token:
                raise RuntimeError("GLPI returned empty session token")
            self._session_token = token
            return token

    async def _ensure_token(self) -> str:
        """Return valid session token, initializing if needed."""
        if not self._session_token:
            await self._init_session()
        return self._session_token  # type: ignore[return-value]

    async def close(self) -> None:
        """Close persistent HTTP session. Call on shutdown."""
        if self._http and not self._http.closed:
            # Kill GLPI session first
            if self._session_token:
                try:
                    headers = self._common_headers()
                    headers["Session-Token"] = self._session_token
                    await self._http.get(
                        f"{self._api_url}/killSession",
                        headers=headers,
                    )
                except Exception:
                    pass
                self._session_token = None
            await self._http.close()
            self._http = None

    async def _api_get(self, endpoint: str, params: dict[str, Any] | None = None) -> Any:
        """Make authenticated GET request to GLPI API."""
        token = await self._ensure_token()
        http = await self._get_http()

        headers = self._common_headers()
        headers["Session-Token"] = token
        async with http.get(
            f"{self._api_url}/{endpoint}",
            headers=headers,
            params=params,
        ) as resp:
            if resp.status == 401:
                # Token expired, retry once
                await self._init_session()
                headers["Session-Token"] = self._session_token
                async with http.get(
                    f"{self._api_url}/{endpoint}",
                    headers=headers,
                    params=params,
                ) as resp2:
                    if resp2.status != 200:
                        text = await resp2.text()
                        raise RuntimeError(f"GLPI API error ({resp2.status}): {text[:200]}")
                    return await resp2.json()
            if resp.status == 206:
                # Partial content (paginated)
                return await resp.json()
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"GLPI API error ({resp.status}): {text[:200]}")
            return await resp.json()

    async def _api_post(self, endpoint: str, data: dict[str, Any]) -> Any:
        """Make authenticated POST request to GLPI API."""
        token = await self._ensure_token()
        http = await self._get_http()

        headers = self._common_headers()
        headers["Session-Token"] = token
        headers["Content-Type"] = "application/json"

        async with http.post(
            f"{self._api_url}/{endpoint}",
            headers=headers,
            json={"input": data},
        ) as resp:
            if resp.status in (200, 201):
                return await resp.json()
            text = await resp.text()
            raise RuntimeError(f"GLPI API POST error ({resp.status}): {text[:200]}")

    async def _api_put(self, endpoint: str, data: dict[str, Any]) -> Any:
        """Make authenticated PUT request to GLPI API."""
        token = await self._ensure_token()
        http = await self._get_http()

        headers = self._common_headers()
        headers["Session-Token"] = token
        headers["Content-Type"] = "application/json"

        async with http.put(
            f"{self._api_url}/{endpoint}",
            headers=headers,
            json={"input": data},
        ) as resp:
            if resp.status == 200:
                return await resp.json()
            text = await resp.text()
            raise RuntimeError(f"GLPI API PUT error ({resp.status}): {text[:200]}")

    async def _api_delete(self, endpoint: str) -> Any:
        """Make authenticated DELETE request to GLPI API."""
        token = await self._ensure_token()
        http = await self._get_http()

        headers = self._common_headers()
        headers["Session-Token"] = token

        async with http.delete(
            f"{self._api_url}/{endpoint}",
            headers=headers,
        ) as resp:
            if resp.status in (200, 204):
                try:
                    return await resp.json()
                except Exception:
                    return True
            text = await resp.text()
            raise RuntimeError(f"GLPI API DELETE error ({resp.status}): {text[:200]}")

    # ═══════════════════════════════════════════════════════════════
    #  Tickets
    # ═══════════════════════════════════════════════════════════════

    @cached(ttl_seconds=30)
    async def get_tickets(
        self, status: str = "open", limit: int = 20, user_id: int | None = None
    ) -> tuple[Optional[list[dict]], Optional[str]]:
        """
        Get tickets list.
        
        Args:
            status: Filter - "open", "closed", "my", "all" (active only), or "archive" (solved+closed)
            limit: Maximum number of tickets to return
            user_id: User ID for filtering "my" tickets
        """
        try:
            params: dict[str, Any] = {
                "range": f"0-{limit - 1}",
                "sort": "15",  # date_mod
                "order": "DESC",
                "forcedisplay[0]": "1",   # name
                "forcedisplay[1]": "2",   # id
                "forcedisplay[2]": "12",  # status
                "forcedisplay[3]": "15",  # date_mod
                "forcedisplay[4]": "3",   # priority
                "forcedisplay[5]": "4",   # requester
                "forcedisplay[6]": "5",   # assigned_to
            }

            # Filter by status
            if status == "open":
                # Status: new(1), assigned(2), planned(3), waiting(4), solved(5), closed(6)
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "lessthan"
                params["criteria[0][value]"] = "5"
            elif status == "new":
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "equals"
                params["criteria[0][value]"] = "1"
            elif status == "work":
                # In work: assigned(2), planned(3), waiting(4)
                # Use explicit OR because some GLPI setups behave oddly with range filters.
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "equals"
                params["criteria[0][value]"] = "2"

                params["criteria[1][link]"] = "OR"
                params["criteria[1][field]"] = "12"
                params["criteria[1][searchtype]"] = "equals"
                params["criteria[1][value]"] = "3"

                params["criteria[2][link]"] = "OR"
                params["criteria[2][field]"] = "12"
                params["criteria[2][searchtype]"] = "equals"
                params["criteria[2][value]"] = "4"
            elif status == "solved":
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "equals"
                params["criteria[0][value]"] = "5"
            elif status == "closed":
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "equals"
                params["criteria[0][value]"] = "6"
            elif status == "my":
                # My active tickets: assigned to current user AND status < 5
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "lessthan"
                params["criteria[0][value]"] = "5"
                # Add user filter if user_id is provided
                if user_id:
                    params["criteria[1][link]"] = "AND"
                    params["criteria[1][field]"] = "5"  # assigned_to
                    params["criteria[1][searchtype]"] = "equals"
                    params["criteria[1][value]"] = str(user_id)
            elif status == "all":
                # "all" means all active — exclude solved(5) & closed(6)
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "lessthan"
                params["criteria[0][value]"] = "5"
            elif status == "archive":
                # Legacy: solved(5) + closed(6)
                params["criteria[0][field]"] = "12"
                params["criteria[0][searchtype]"] = "morethan"
                params["criteria[0][value]"] = "4"

            data = await self._api_get("search/Ticket", params)

            items = data.get("data", []) if isinstance(data, dict) else []
            tickets: list[dict] = []

            for item in items:
                tid_raw = item.get("2", 0)
                st_raw = item.get("12", 1)
                pr_raw = item.get("3", 3)

                try:
                    tid = int(tid_raw)
                except Exception:
                    tid = 0

                try:
                    st = int(st_raw)
                except Exception:
                    st = 1

                try:
                    pr = int(pr_raw)
                except Exception:
                    pr = 3

                tickets.append({
                    "id": tid,
                    "name": item.get("1", "Без названия"),
                    "status": st,
                    "date_mod": item.get("15", ""),
                    "priority": pr,
                })

            return tickets, None

        except Exception as exc:
            logger.error("GLPI get_tickets error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached(ttl_seconds=30)
    async def get_ticket(self, ticket_id: int) -> tuple[Optional[dict], Optional[str]]:
        """Get single ticket details."""
        try:
            data = await self._api_get(f"Ticket/{ticket_id}")
            if not isinstance(data, dict):
                return None, "Invalid response"

            ticket = {
                "id": data.get("id"),
                "name": data.get("name", ""),
                "content": data.get("content", ""),
                "status": data.get("status", 1),
                "priority": data.get("priority", 3),
                "urgency": data.get("urgency", 3),
                "impact": data.get("impact", 3),
                "date": data.get("date", ""),
                "date_mod": data.get("date_mod", ""),
                "type": data.get("type", 1),
                "itilcategories_id": data.get("itilcategories_id", 0),
            }
            return ticket, None

        except Exception as exc:
            logger.error("GLPI get_ticket error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def create_ticket(
        self,
        name: str,
        content: str,
        priority: int = 3,
        urgency: int = 3,
        ticket_type: int = 1,
    ) -> tuple[Optional[int], Optional[str]]:
        """Create a new ticket. Returns ticket ID."""
        try:
            data = {
                "name": name,
                "content": content,
                "priority": priority,
                "urgency": urgency,
                "type": ticket_type,  # 1=incident, 2=request
            }
            result = await self._api_post("Ticket", data)

            ticket_id: int | None = None
            if isinstance(result, dict) and "id" in result:
                ticket_id = result["id"]
            elif isinstance(result, list) and len(result) > 0:
                ticket_id = result[0].get("id")

            if ticket_id is not None:
                await _invalidate_glpi_cache()
                return ticket_id, None
            return None, "Unexpected response"

        except Exception as exc:
            logger.error("GLPI create_ticket error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def update_ticket(
        self, ticket_id: int, updates: dict[str, Any]
    ) -> tuple[bool, Optional[str]]:
        """Update ticket fields."""
        try:
            updates["id"] = ticket_id
            await self._api_put(f"Ticket/{ticket_id}", updates)
            await _invalidate_glpi_cache()
            return True, None

        except Exception as exc:
            logger.error("GLPI update_ticket error: %s", exc)
            return False, str(exc)
        except Exception:
            raise

    async def add_ticket_followup(
        self, ticket_id: int, content: str
    ) -> tuple[bool, Optional[str]]:
        """Add a followup/comment to ticket."""
        try:
            data = {
                "items_id": ticket_id,
                "itemtype": "Ticket",
                "content": content,
            }
            await self._api_post("ITILFollowup", data)
            await _invalidate_glpi_cache()
            return True, None

        except Exception as exc:
            logger.error("GLPI add_ticket_followup error: %s", exc)
            return False, str(exc)
        except Exception:
            raise

    async def delete_ticket(self, ticket_id: int) -> tuple[bool, Optional[str]]:
        """Delete a ticket by ID. Returns (success, error)."""
        try:
            await self._api_delete(f"Ticket/{ticket_id}")
            await _invalidate_glpi_cache()
            return True, None
        except Exception as exc:
            logger.error("GLPI delete_ticket error: %s", exc)
            return False, str(exc)

    # ═══════════════════════════════════════════════════════════════
    #  Projects
    # ═══════════════════════════════════════════════════════════════

    @cached(ttl_seconds=30)
    async def get_projects(
        self, filter_type: str = "all", limit: int = 20
    ) -> tuple[Optional[list[dict]], Optional[str]]:
        """
        Get projects list.
        
        Args:
            filter_type: Filter - "active" (not completed) or "all"
            limit: Maximum number of projects to return
        """
        try:
            params: dict[str, Any] = {
                "range": f"0-{limit - 1}",
                "sort": "15",
                "order": "DESC",
                "forcedisplay[0]": "1",   # name
                "forcedisplay[1]": "2",   # id
                "forcedisplay[2]": "12",  # projectstates_id
                "forcedisplay[3]": "15",  # date_mod
                "forcedisplay[4]": "22",  # percent_done
            }

            # Filter for active projects (not completed)
            if filter_type == "active":
                # Exclude completed projects (typical state IDs: 3=completed, 4=closed)
                params["criteria[0][link]"] = "AND"
                params["criteria[0][field]"] = "12"  # projectstates_id
                params["criteria[0][searchtype]"] = "lessthan"
                params["criteria[0][value]"] = "3"  # Less than completed

            data = await self._api_get("search/Project", params)

            items = data.get("data", []) if isinstance(data, dict) else []
            projects = []
            for item in items:
                projects.append({
                    "id": item.get("2", "?"),
                    "name": item.get("1", "Без названия"),
                    "status": item.get("12", 0),
                    "date_mod": item.get("15", ""),
                    "percent_done": item.get("22", 0),
                })
            return projects, None

        except Exception as exc:
            logger.error("GLPI get_projects error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached(ttl_seconds=30)
    async def get_project(self, project_id: int) -> tuple[Optional[dict], Optional[str]]:
        """Get single project details."""
        try:
            data = await self._api_get(f"Project/{project_id}")
            if not isinstance(data, dict):
                return None, "Invalid response"

            project = {
                "id": data.get("id"),
                "name": data.get("name", ""),
                "content": data.get("content", ""),
                "status": data.get("projectstates_id", 0),
                "date": data.get("date", ""),
                "date_mod": data.get("date_mod", ""),
                "plan_start_date": data.get("plan_start_date", ""),
                "plan_end_date": data.get("plan_end_date", ""),
                "percent_done": data.get("percent_done", 0),
            }
            return project, None

        except Exception as exc:
            logger.error("GLPI get_project error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def create_project(
        self, name: str, content: str = ""
    ) -> tuple[Optional[int], Optional[str]]:
        """Create a new project. Returns project ID."""
        try:
            data = {"name": name, "content": content}
            result = await self._api_post("Project", data)

            project_id: int | None = None
            if isinstance(result, dict) and "id" in result:
                project_id = result["id"]
            elif isinstance(result, list) and len(result) > 0:
                project_id = result[0].get("id")

            if project_id is not None:
                await _invalidate_glpi_cache()
                return project_id, None
            return None, "Unexpected response"

        except Exception as exc:
            logger.error("GLPI create_project error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def update_project(
        self, project_id: int, updates: dict[str, Any]
    ) -> tuple[bool, Optional[str]]:
        """Update project fields."""
        try:
            updates["id"] = project_id
            await self._api_put(f"Project/{project_id}", updates)
            await _invalidate_glpi_cache()
            return True, None

        except Exception as exc:
            logger.error("GLPI update_project error: %s", exc)
            return False, str(exc)
        except Exception:
            raise

    # ═══════════════════════════════════════════════════════════════
    #  Assets
    # ═══════════════════════════════════════════════════════════════

    @cached(ttl_seconds=120)
    async def search_computers(self, query: str, limit: int = 10) -> tuple[Optional[list[dict]], Optional[str]]:
        """Search GLPI computers by name or DNS fragment."""
        try:
            params: dict[str, Any] = {
                "range": f"0-{limit - 1}",
                "sort": "1",
                "order": "ASC",
                "forcedisplay[0]": "1",   # name
                "forcedisplay[1]": "2",   # id
                "forcedisplay[2]": "5",   # serial (common)
                "forcedisplay[3]": "40",  # os (common)
            }
            params["criteria[0][field]"] = "1"
            params["criteria[0][searchtype]"] = "contains"
            params["criteria[0][value]"] = query

            data = await self._api_get("search/Computer", params)
            items = data.get("data", []) if isinstance(data, dict) else []
            computers = []
            for item in items:
                computers.append({
                    "id": item.get("2", "?"),
                    "name": item.get("1", ""),
                    "serial": item.get("5", ""),
                    "os": item.get("40", ""),
                })
            return computers, None
        except Exception as exc:
            logger.error("GLPI search_computers error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached(ttl_seconds=120)
    async def search_computers_by_ip(self, ip: str, limit: int = 10) -> tuple[Optional[list[dict]], Optional[str]]:
        """Best-effort search GLPI computers by IP address."""
        field_candidates = ["23", "24", "25", "29", "30"]
        for field in field_candidates:
            try:
                params: dict[str, Any] = {
                    "range": f"0-{limit - 1}",
                    "sort": "1",
                    "order": "ASC",
                    "forcedisplay[0]": "1",
                    "forcedisplay[1]": "2",
                    "forcedisplay[2]": "5",
                    "forcedisplay[3]": "40",
                }
                params["criteria[0][field]"] = field
                params["criteria[0][searchtype]"] = "contains"
                params["criteria[0][value]"] = ip

                data = await self._api_get("search/Computer", params)
                items = data.get("data", []) if isinstance(data, dict) else []
                if not items:
                    continue
                computers = []
                for item in items:
                    computers.append({
                        "id": item.get("2", "?"),
                        "name": item.get("1", ""),
                        "serial": item.get("5", ""),
                        "os": item.get("40", ""),
                    })
                return computers, None
            except Exception:
                continue
        return None, "not found"

    @cached(ttl_seconds=120)
    async def search_printers(self, query: str, limit: int = 10) -> tuple[Optional[list[dict]], Optional[str]]:
        """Search GLPI printers by name."""
        try:
            params: dict[str, Any] = {
                "range": f"0-{limit - 1}",
                "sort": "1",
                "order": "ASC",
                "forcedisplay[0]": "1",   # name
                "forcedisplay[1]": "2",   # id
                "forcedisplay[2]": "5",   # serial (common)
                "forcedisplay[3]": "7",   # location (common)
            }
            params["criteria[0][field]"] = "1"
            params["criteria[0][searchtype]"] = "contains"
            params["criteria[0][value]"] = query

            data = await self._api_get("search/Printer", params)
            items = data.get("data", []) if isinstance(data, dict) else []
            printers = []
            for item in items:
                printers.append({
                    "id": item.get("2", "?"),
                    "name": item.get("1", ""),
                    "serial": item.get("5", ""),
                    "location": item.get("7", ""),
                })
            return printers, None
        except Exception as exc:
            logger.error("GLPI search_printers error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached(ttl_seconds=120)
    async def search_printers_by_ip(self, ip: str, limit: int = 10) -> tuple[Optional[list[dict]], Optional[str]]:
        """Best-effort search GLPI printers by IP address."""
        field_candidates = ["23", "24", "25", "29", "30"]
        for field in field_candidates:
            try:
                params: dict[str, Any] = {
                    "range": f"0-{limit - 1}",
                    "sort": "1",
                    "order": "ASC",
                    "forcedisplay[0]": "1",
                    "forcedisplay[1]": "2",
                    "forcedisplay[2]": "5",
                    "forcedisplay[3]": "7",
                }
                params["criteria[0][field]"] = field
                params["criteria[0][searchtype]"] = "contains"
                params["criteria[0][value]"] = ip

                data = await self._api_get("search/Printer", params)
                items = data.get("data", []) if isinstance(data, dict) else []
                if not items:
                    continue
                printers = []
                for item in items:
                    printers.append({
                        "id": item.get("2", "?"),
                        "name": item.get("1", ""),
                        "serial": item.get("5", ""),
                        "location": item.get("7", ""),
                    })
                return printers, None
            except Exception:
                continue
        return None, "not found"

    # ═══════════════════════════════════════════════════════════════
    #  Knowledge Base
    # ═══════════════════════════════════════════════════════════════

    @cached()
    async def search_kb(self, query: str = "", limit: int = 20) -> tuple[Optional[list[dict]], Optional[str]]:
        """Search knowledge base articles."""
        try:
            params: dict[str, Any] = {
                "range": f"0-{limit - 1}",
                "sort": "2",  # sort by id desc
                "order": "DESC",
                "forcedisplay[0]": "1",  # name
                "forcedisplay[1]": "2",  # id
                "forcedisplay[2]": "3",  # date
                "forcedisplay[3]": "5",  # views
                "forcedisplay[4]": "4",  # category
            }

            if query:
                # Search by name (field 1) containing query
                params["criteria[0][field]"] = "1"  # name
                params["criteria[0][searchtype]"] = "contains"
                params["criteria[0][value]"] = query

            data = await self._api_get("search/KnowbaseItem", params)

            if isinstance(data, dict):
                items = data.get("data", [])
                total = data.get("totalcount", 0)
                logger.debug("GLPI search response keys sample: %s", items[0].keys() if items else "empty")
            else:
                items = data if isinstance(data, list) else []
                total = len(items)

            articles = []
            for item in items:
                articles.append({
                    "id": item.get("2", item.get("id", "?")),
                    "name": item.get("1", item.get("name", "Без названия")),
                    "date": item.get("3", item.get("date", "")),
                    "category": item.get("4", item.get("knowbaseitemcategories_id", "")),
                    "views": item.get("5", item.get("view", 0)),
                })

            return articles, None

        except Exception as exc:
            logger.error("GLPI search_kb error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached()
    async def get_kb_article(self, article_id: int) -> tuple[Optional[dict], Optional[str]]:
        """Get a single knowledge base article with full content."""
        try:
            data = await self._api_get(f"KnowbaseItem/{article_id}")

            if not isinstance(data, dict):
                return None, "Invalid response"

            article = {
                "id": data.get("id"),
                "name": data.get("name", "Без названия"),
                "answer": data.get("answer", ""),
                "date": data.get("date", ""),
                "date_mod": data.get("date_mod", ""),
                "view": data.get("view", 0),
                "is_faq": data.get("is_faq", 0),
            }
            return article, None

        except Exception as exc:
            logger.error("GLPI get_kb_article error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    @cached()
    async def get_kb_categories(self) -> tuple[Optional[list[dict]], Optional[str]]:
        """Get knowledge base categories."""
        try:
            data = await self._api_get(
                "KnowbaseItemCategory",
                params={"range": "0-49"},
            )

            if isinstance(data, list):
                categories = [
                    {"id": c.get("id"), "name": c.get("completename", c.get("name", "?"))}
                    for c in data
                ]
            else:
                categories = []

            return categories, None

        except Exception as exc:
            logger.error("GLPI get_kb_categories error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def create_kb_article(
        self, name: str, answer: str, category_id: int = 0, is_faq: bool = False
    ) -> tuple[Optional[int], Optional[str]]:
        """Create a new KB article. Returns article ID."""
        try:
            data = {
                "name": name,
                "answer": answer,
                "is_faq": 1 if is_faq else 0,
            }
            if category_id:
                data["knowbaseitemcategories_id"] = category_id

            result = await self._api_post("KnowbaseItem", data)

            article_id: int | None = None
            if isinstance(result, dict) and "id" in result:
                article_id = result["id"]
            elif isinstance(result, list) and len(result) > 0:
                article_id = result[0].get("id")

            if article_id is not None:
                await _invalidate_glpi_cache()
                return article_id, None
            return None, "Unexpected response"

        except Exception as exc:
            logger.error("GLPI create_kb_article error: %s", exc)
            return None, str(exc)
        except Exception:
            raise

    async def update_kb_article(
        self, article_id: int, updates: dict[str, Any]
    ) -> tuple[bool, Optional[str]]:
        """Update KB article fields."""
        try:
            updates["id"] = article_id
            await self._api_put(f"KnowbaseItem/{article_id}", updates)
            await _invalidate_glpi_cache()
            return True, None

        except Exception as exc:
            logger.error("GLPI update_kb_article error: %s", exc)
            return False, str(exc)
        except Exception:
            raise
