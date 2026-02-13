# MrHat Bot

> Telegram bot for IT departments: Active Directory, GLPI, VMware, Network, Printers — all in one chat interface.

[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://python.org)
[![aiogram 3.x](https://img.shields.io/badge/aiogram-3.x-blue.svg)](https://docs.aiogram.dev/)

MrHat gives your IT team a single Telegram interface to manage Active Directory users, groups, servers, GPOs, GLPI tickets, VMware VMs, network inventory, and printers — without switching between 6 different admin consoles.

## Features

| Module | What it does |
|--------|-------------|
| **Active Directory** | Create/disable/enable/unlock users, reset passwords, manage groups, browse GPOs, multi-domain |
| **Servers** | List DCs and member servers, view user sessions, read event logs, remote reboot |
| **GLPI** | Search tickets, create tickets, knowledge base, project management, assignment tracking |
| **VMware vCenter** | Browse VMs by datacenter/host, power control, snapshot lifecycle |
| **Network Center** | Host inventory, nmap scan presets (fast/normal/deep), host enrichment from AD/GLPI/vCenter/DNS |
| **Printers** | List print servers, manage queues, control spooler, monitor jobs |
| **Security** | RBAC (superadmin/admin/operator), input validation, audit trail, rate limiting |

## Quick Start

### 1. Clone

```bash
git clone https://github.com/GamichPro/mrhat-bot.git
cd mrhat-bot
```

### 2. Install

```bash
python -m venv venv
venv\Scripts\activate     # Windows
# source venv/bin/activate  # Linux/macOS
pip install -r requirements.txt
```

### 3. Configure

```bash
cp .env.example .env
```

Edit `.env` — minimum required:

```env
BOT_TOKEN=your_bot_token_from_botfather
BOT_OWNER_ID=your_telegram_id
BOT_SUPERADMIN_IDS=your_telegram_id

AD_DOMAIN=corp.example.com
AD_SERVER=dc01.corp.example.com
AD_BASE_OU=OU=Users,DC=corp,DC=example,DC=com
```

Optional integrations (enable by filling in credentials):
- **GLPI**: `GLPI_URL`, `GLPI_USER`, `GLPI_PASSWORD`, `GLPI_APP_TOKEN`
- **VMware**: `VCENTER_HOST`, `VCENTER_USER`, `VCENTER_PASSWORD`
- **Multi-domain**: `AD_DOMAINS={"corp.example.com": {"label": "Corp", "base_ou": "DC=corp,DC=example,DC=com"}}`
- **Network**: `NETWORK_SEGMENTS=[{"key": "office", "label": "Office", "cidr": "192.168.1.0/24"}]`

See [.env.example](.env.example) for all options.

### 4. Prerequisites

Windows Server with AD PowerShell module:

```powershell
Import-Module ActiveDirectory   # verify it works
# If missing:
Install-WindowsFeature -Name RSAT-AD-PowerShell
```

### 5. Run

```bash
python -m bot.main
```

## Architecture

```
Telegram User
    |
aiogram Dispatcher
    |-- StrictPrivateAndDashboardMiddleware (scope guard)
    |-- PublicGlpiOnlyMiddleware (GLPI public, admin features owner-only)
    |-- RateLimitMiddleware
    |-- AuthMiddleware + AuditMiddleware (per router)
    |
Handler --> ADService --> PowerShellRunner --> scripts/*.ps1
                                                  |
                                              JSON stdout
                                                  |
                                          OperationResult --> Telegram reply
```

**Key design decisions:**
- All AD operations execute PowerShell scripts that return `{"success": bool, "data": ..., "error": ...}`
- Passwords never appear in `OperationResult.data` (returned as separate tuple element)
- FSM (Finite State Machine) for multi-step workflows (user creation wizard)
- All user input validated against regex patterns before reaching PowerShell
- LDAP special characters escaped per RFC 4515

## Bot Commands

### User Management
| Command | Role | Description |
|---------|------|-------------|
| `/userinfo <login>` | Operator | User details, groups, sessions |
| `/adduser` | Superadmin | Create new user (wizard) |
| `/resetpw <login>` | Admin | Reset password |
| `/disableuser <login>` | Admin | Disable account |
| `/enableuser <login>` | Admin | Enable account |
| `/unlockuser <login>` | Admin | Unlock locked account |

### Search & Discovery
| Command | Role | Description |
|---------|------|-------------|
| `/search <query>` | Operator | Search users by name/login |
| `/find <query>` | Operator | Multi-tab search (users, groups, GPOs) |
| `/groups [query]` | Operator | List security groups |
| `/domainadmins` | Operator | List domain administrators |
| `/gpolist` | Operator | List all GPOs |

### Infrastructure
| Command | Role | Description |
|---------|------|-------------|
| `/servers` | Operator | List servers |
| `/vms [query]` | Operator | Browse VMs |
| `/printers` | Operator | List print servers |
| `/net` | Operator | Network inventory & scanning |
| `/glpi` | Everyone | GLPI menu |

### Administration
| Command | Role | Description |
|---------|------|-------------|
| `/admin` | Owner | Admin menu |
| `/health` | Operator | Bot status |
| `/menu` | Operator | Main menu with domain selector |

## Role Model

| Role | Access |
|------|--------|
| **Owner** | Full access, bot management |
| **Superadmin** | User creation, server reboot, debug |
| **Admin** | Password resets, disable/enable, group management |
| **Operator** | Read-only: search, view users/servers/VMs |

Roles are assigned via `.env`:
```env
BOT_OWNER_ID=123456789
BOT_SUPERADMIN_IDS=123456789
BOT_ADMIN_IDS=123456789,987654321
BOT_OPERATOR_IDS=123456789,987654321,111222333
```

## Project Structure

```
mrhat-bot/
├── bot/
│   ├── handlers/         # Telegram command handlers (10 modules)
│   ├── middlewares/       # Auth, audit, rate limiting
│   ├── models/            # Pydantic schemas
│   ├── services/          # Business logic (AD, GLPI, network, etc.)
│   ├── utils/             # Helpers, caching, callback parsing
│   ├── webapp/            # Optional REST API
│   └── main.py            # Entry point
├── config/
│   ├── settings.py        # Pydantic-settings configuration
│   └── constants.py       # Callback actions, pagination, limits
├── scripts/               # 40+ PowerShell scripts for AD/server/printer ops
├── tests/                 # Pytest suite (mocked, no AD required)
├── docs/                  # Architecture and guides
├── .env.example           # Configuration template
└── requirements.txt
```

## Running Tests

Tests are fully mocked — no Windows Server or AD required:

```bash
pytest tests/ -v
```

## Deployment Options

### Windows Service (recommended for production)

Use [NSSM](https://nssm.cc/) to register as a Windows service:

```powershell
nssm install MrHatBot "C:\path\to\venv\Scripts\python.exe" "-m bot.main"
nssm set MrHatBot AppDirectory "C:\path\to\mrhat-bot"
nssm start MrHatBot
```

### Webhook Mode

Set in `.env` for production behind a reverse proxy:

```env
BOT_WEBHOOK_URL=https://bot.example.com/webhook
BOT_WEBHOOK_SECRET=your_random_secret
BOT_WEBHOOK_HOST=0.0.0.0
BOT_WEBHOOK_PORT=8443
```

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes
4. Push to the branch
5. Open a Pull Request

## Security

If you discover a security vulnerability, please report it responsibly via [GitHub Issues](https://github.com/GamichPro/mrhat-bot/issues) with the `security` label, or email max@gamich.pro.

**Do NOT** open a public issue for critical vulnerabilities — contact us directly.

## License

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE).

You are free to use, modify, and distribute this software. If you run a modified version as a network service, you must make your source code available to users of that service.

For commercial licensing options (proprietary modifications, SaaS redistribution without AGPL obligations), contact max@gamich.pro.

---

Built with Python, aiogram, and PowerShell. Made for IT teams who prefer chat over consoles.
