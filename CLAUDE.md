# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Run the bot
python -m bot.main

# Run tests (no AD/Windows required — all mocked)
pytest tests/ -v

# Run a single test
pytest tests/test_ad_service.py -v -k "test_name"

# Install dependencies
pip install -r requirements.txt

# Lint / format
ruff check bot/ config/ tests/
black bot/ config/ tests/
```

## Architecture

Telegram bot for Active Directory management. Python 3.11+ / aiogram 3.x / PowerShell scripts on Windows Server.

### Request flow

```
Telegram → aiogram Dispatcher → OwnerOnlyMiddleware (global, hardcoded IDs)
  → Router → AuthMiddleware (superadmin_ids from .env) → Handler
  → ADService → PowerShellRunner → asyncio.create_subprocess_exec → scripts/*.ps1
  → JSON stdout → OperationResult → formatted HTML → Telegram reply
```

### Two-layer auth

1. **OwnerOnlyMiddleware** (`bot/middlewares/auth.py:21-28`): Global outer middleware with hardcoded `ALLOWED_IDS` set. Silently drops all updates from unknown users.
2. **AuthMiddleware**: Per-router middleware checking `settings.bot.superadmin_ids` (from `.env`) and `allowed_chat_ids`. Returns "access denied" message.

The `/start` router has NO auth middleware — it's public.

### PowerShell integration

`PowerShellRunner` (`bot/services/powershell_runner.py`) executes scripts asynchronously:
- Uses `-Command` (not `-File`) with `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8` prefix
- All parameters are validated against `SAFE_PATTERNS` regex dict before execution
- Dangerous shell chars (`;|&` etc.) are blocked except for `OUPath`, `Password`, `NewPassword`, `VCenterPassword`
- Every PS script MUST output JSON: `{"success": bool, "data": ..., "error": ...}`

### Key patterns

- **Pydantic models** (`bot/models/schemas.py`): All use `model_config = {"populate_by_name": True, "loc_by_alias": False}` for case-insensitive PS JSON field mapping (e.g., `SamAccountName` → `sam_account_name`)
- **Password handling**: `ADService` returns passwords as a separate tuple element, never in `OperationResult.data` (prevents log exposure)
- **FSM**: Multi-step workflows (e.g., `/adduser`) use aiogram `StatesGroup` with `MemoryStorage`
- **HTML formatting**: All output uses `_esc()` helper from `bot/utils/helpers.py` for HTML entity escaping
- **Audit**: All operations logged to SQLite `data/audit.db` via `bot/services/audit_notifier.py`

### Adding a new command

1. Create handler in `bot/handlers/new_feature.py` with a `Router`
2. Register in `bot/main.py::_build_dispatcher()` — attach `AuthMiddleware` to both `.message` and `.callback_query`
3. If it calls AD, create `scripts/new_op.ps1` returning the standard JSON contract
4. Update `/help` text in `bot/handlers/start.py`
5. Add `BotCommand` entry in `bot/main.py` command registration

### Configuration

All config via `.env` → `config/settings.py` (pydantic-settings). Singleton: `from config.settings import settings`

Settings groups: `settings.bot`, `settings.ad`, `settings.vcenter`, `settings.glpi`, `settings.db`, `settings.log`

Multi-domain: `from config.settings import DOMAINS` — dict keyed by FQDN, loaded from `AD_DOMAINS` env var (JSON)

### Testing

Tests mock `PowerShellRunner` and `settings` — no Windows/AD needed. See `tests/conftest.py` for `mock_settings` fixture that patches the settings singleton.

## Gotchas

- **Telegram limits**: Messages max 4096 chars (split with `_split_text()`), callback data max 64 bytes (truncate query strings)
- **Cyrillic in regex**: `SAFE_PATTERNS` includes `а-яА-ЯёЁ` for Russian AD environments — keep this when modifying patterns
- **FrozenSet[int] validator**: `BotSettings` has a `field_validator` that handles single `int` values (not just comma-separated strings)
- **Router order matters**: Start router registered first so `/start` and `/help` always work
- **PowerShell timeout**: Default 30s from `AD_OPERATION_TIMEOUT`. Large group queries may need more
