# 🎩 AD Bot — Мистер Шляпа

> *"Эй, Гаррисон, твой сервер мёртв. Совсем мёртв."* — Mr. Hat

A secure, enterprise-grade Telegram bot for managing Active Directory users and groups from the convenience of Telegram. Built with Python 3.11+, aiogram 3.x, and PowerShell automation on Windows Server.

## 📢 Recent Updates (2026-02-10)

- 🌐 **Network Center** — inventory, scanning presets, host cards, and enrichment
- 🧠 **Host Enrichment** — AD/GLPI/vCenter/DNS data with caching and scheduled refresh
- 🖨️ **Printers** — monitoring queues, spooler control, and job management
- 🔧 **Telemetry** — enrichment reports and source coverage summaries
- 📚 **Docs refreshed** — updated architecture + network modules

👉 **Details:** [CHANGELOG.md](CHANGELOG.md) | [Mr Hat Chronicles](docs/MR_HAT_CHRONICLES.md)

## Features

### Active Directory Management
- **User Management**: Create, disable, enable, unlock, and reset passwords for AD accounts
- **Group Management**: Add/remove users from groups, browse groups with pagination, list group members
- **GPO Management**: List GPOs, view GPO reports and settings
- **User Search**: Find users by login, name, or email address
- **User Sessions**: Track active user logons and sessions (via event logs)

### Server Management
- **List Servers**: View all domain controllers and member servers
- **User Sessions**: See connected users on a specific server
- **Event Monitoring**: View critical system events with filtering
- **Server Control**: Reboot servers remotely

### VMware vSphere Integration
- **VM Listing**: Browse virtual machines with status and resource info
- **Power Management**: Start, stop, restart, or shutdown VMs
- **Snapshot Management**: Create, list, revert, and delete VM snapshots

### Knowledge Management
- **GLPI Knowledge Base**: Search and view IT service management articles

### Network Center
- **Host Inventory**: Database of known hosts, tags, and segments
- **Scan Presets**: Fast/Normal/Deep presets with segment filters
- **Host Cards**: Ports, DNS, OS guess, suspicious ports highlight
- **Auto-Tagging**: PC-* / PRN-* patterns to classify computers and printers
- **Enrichment**: AD/GLPI/vCenter/DNS with cached results
- **Reports**: Coverage summary by source (AD/GLPI/VMware/DNS)

### Printers
- **Printer Inventory**: List printers and queues
- **Jobs**: View, remove, and manage print jobs
- **Spooler Control**: Restart/pause/resume spooler
- **Monitoring**: Basic health checks

### Infrastructure
- **Multi-Domain Support**: Manage multiple AD domains simultaneously
- **Audit Logging**: SQLite-based audit trail of all operations with timestamps
- **Role-Based Access Control**: Superadmin access model for fine-grained authorization
- **Secure Credentials**: Environment-based configuration, service account support
- **Async First**: Built on aiogram 3.x with full async/await support
- **Stateful Operations**: FSM (Finite State Machine) for multi-step user creation workflows

## Requirements

- **Python**: 3.11 or higher
- **Windows Server**: With Active Directory module installed
- **PowerShell**: 5.0+ (for AD cmdlet support)
- **Telegram Bot Token**: From [@BotFather](https://t.me/BotFather)
- **Active Directory Credentials**: Service account with appropriate AD permissions
- **SQLite**: (included via aiosqlite)

## Installation

### 1. Clone or Download the Project

```bash
git clone https://github.com/yourusername/ad_bot.git
cd ad_bot
```

### 2. Create Virtual Environment (Recommended)

```bash
python -m venv venv
venv\Scripts\activate.bat
```

On PowerShell:
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables

Copy `.env.example` to `.env` and update with your values:

```bash
cp .env.example .env
```

Edit `.env`:

```env
# Telegram Bot
BOT_TOKEN=123456789:AABBccDDeeFFggHHiiJJkkLLmmNNooPPqqR
BOT_SUPERADMIN_IDS=111111111,222222222

# Active Directory
AD_DOMAIN=corp.example.com
AD_SERVER=dc01.corp.example.com
AD_BASE_OU=OU=Users,DC=corp,DC=example,DC=com
AD_SERVICE_USER=CORP\svc-adbot
AD_SERVICE_PASSWORD=S3cureP@ssw0rd!
AD_POWERSHELL_PATH=C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe
AD_OPERATION_TIMEOUT=30
AD_DEFAULT_PASSWORD_LENGTH=16
AD_FORCE_CHANGE_PASSWORD=true

# VMware vCenter (optional, for /vms commands)
VCENTER_SERVER=vcenter.corp.example.com
VCENTER_USER=bot@vsphere.local
VCENTER_PASSWORD=VCenterPassword123

# GLPI Knowledge Base (optional, for /kb commands)
GLPI_URL=https://glpi.corp.example.com
GLPI_USER=telegram_bot
GLPI_PASSWORD=GLPIPassword123
GLPI_APP_TOKEN=glpi_api_token_here

# Database
DB_PATH=data/audit.db
DB_AUDIT_RETENTION_DAYS=30
DB_AUDIT_EXPORT_DIR=data/audit_archive
DB_AUDIT_EXPORT_INTERVAL_HOURS=24
DB_AUDIT_EXPORT_COMPRESS=true
DB_AUDIT_EXPORT_KEEP_DAYS=90
DB_MAINTENANCE_INTERVAL_HOURS=168
DB_MAINTENANCE_ANALYZE=true

# Logging
LOG_LEVEL=INFO
LOG_FILE=data/bot.log
```

### 5. Verify PowerShell AD Module

Run on the target Windows Server:

```powershell
Import-Module ActiveDirectory
Get-ADUser -Identity testuser
```

If this fails, install the AD module:

```powershell
Install-WindowsFeature -Name RSAT-AD-PowerShell
```

### 6. Create Service Account (Optional but Recommended)

Create a dedicated service account in Active Directory with minimal required permissions:

```powershell
New-ADUser -Name "AD Bot Service" -SamAccountName "svc-adbot" `
  -UserPrincipalName "svc-adbot@corp.example.com" `
  -PasswordNeverExpires $true -Enabled $true `
  -Password (ConvertTo-SecureString "TempPassword!123" -AsPlainText -Force)
```

Grant necessary permissions:
- Reset passwords
- Enable/disable users
- Unlock user accounts
- Manage group membership

## Running the Bot

### Manual Start

```bash
python -m bot.main
```

Expected output:
```
2026-02-09 10:30:15 | INFO     | bot.main | Starting AD Management Bot
2026-02-09 10:30:16 | INFO     | bot.main | Bot is ready. Polling started.
```

### Install as Windows Service (Recommended for Production)

The project includes a PowerShell script to register the bot as a Windows service:

```powershell
# Run as Administrator
.\scripts\install_service.ps1 -PythonPath "C:\path\to\venv\Scripts\python.exe" `
  -BotPath "C:\path\to\ad_bot" `
  -ServiceName "ADBotService"
```

After installation, manage the service via Services.msc or:

```powershell
# Start
Start-Service -Name ADBotService

# Stop
Stop-Service -Name ADBotService

# View logs
Get-EventLog -LogName Application -Source "ADBotService" -Newest 20
```

## Commands
