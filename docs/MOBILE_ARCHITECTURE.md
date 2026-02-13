# Mr. Hat Mobile — Архитектурное решение
## Мобильное приложение IT-отдела LiteMobile

> *"Гаррисон, хватит тыкать в Telegram. У нас теперь есть нормальное приложение."* — Mr. Hat

**Версия:** 1.0  
**Дата:** 2026-02-11  
**Автор:** DevOps Architecture Team  

---

## 1. Executive Summary

Перевод Telegram-бота «Мистер Шляпа» в нативное мобильное приложение для IT-отдела LiteMobile. Бот уже покрывает: Active Directory, VMware vSphere, GLPI, Network Center, Printers, Audit. Мобильное приложение наследует все модули, добавляя нативный UX, push-уведомления, offline-режим и биометрическую авторизацию.

---

## 2. Текущая архитектура (AS-IS)

```
┌──────────────┐     ┌───────────────────────────────────────────┐
│  Telegram     │────▸│  Python Bot (aiogram 3.x)                 │
│  Client       │◂────│                                           │
└──────────────┘     │  ┌─────────────┐  ┌─────────────────────┐ │
                     │  │ Middlewares  │  │ Handlers (13 модулей)│ │
                     │  │ - Auth      │  │ - AD, VM, GLPI, Net │ │
                     │  │ - Rate Limit│  │ - Printers, Talk    │ │
                     │  └──────┬──────┘  └──────────┬──────────┘ │
                     │         │                     │            │
                     │  ┌──────▼─────────────────────▼──────────┐ │
                     │  │ Services (24 модуля)                  │ │
                     │  │ ADService → PowerShellRunner → *.ps1  │ │
                     │  │ GLPIService → GLPI REST API           │ │
                     │  │ VCenterService → VMware API            │ │
                     │  │ NetworkScan, PrinterMonitor, AuditLog │ │
                     │  └──────────────────────┬────────────────┘ │
                     │                         │                  │
                     │  ┌──────────────────────▼────────────────┐ │
                     │  │ Data Layer                            │ │
                     │  │ SQLite (audit.db) + Network Inventory │ │
                     │  └───────────────────────────────────────┘ │
                     │                                           │
                     │  Windows Server (PowerShell 5.0+)         │
                     └───────────────────────────────────────────┘
```

### Текущие ограничения
- Telegram = единственный UI (4096 chars, 64 bytes callback data)
- Нет offline-режима
- Нет push-уведомлений (только polling)
- Авторизация по Telegram ID (не корпоративная)
- Нет биометрии
- FSM в памяти (теряется при рестарте)

---

## 3. Целевая архитектура (TO-BE)

```
┌─────────────────────────────────────────────────────────────────────┐
│                        MOBILE CLIENTS                                │
│                                                                     │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────────────────┐  │
│  │  iOS App     │  │ Android App  │  │ Web Dashboard (optional) │  │
│  │  Swift UI    │  │ Jetpack      │  │ React / Next.js          │  │
│  │  + Kotlin    │  │ Compose      │  │                          │  │
│  │  Multiplatf. │  │ + KMP shared │  │                          │  │
│  └──────┬───────┘  └──────┬───────┘  └────────────┬─────────────┘  │
│         │                 │                        │                │
│         └────────────┬────┘────────────────────────┘                │
│                      │                                              │
│              ┌───────▼────────┐                                     │
│              │  API Gateway   │  Kong / Traefik / nginx             │
│              │  + TLS + JWT   │                                     │
│              └───────┬────────┘                                     │
└──────────────────────┼──────────────────────────────────────────────┘
                       │
┌──────────────────────┼──────────────────────────────────────────────┐
│                BACKEND CLUSTER                                       │
│                                                                     │
│  ┌───────────────────▼───────────────────┐                          │
│  │        FastAPI Backend (Python)        │                          │
│  │                                       │                          │
│  │  /api/v1/auth    — JWT + LDAP/AD      │                          │
│  │  /api/v1/users   — AD user CRUD       │                          │
│  │  /api/v1/groups  — AD group mgmt      │                          │
│  │  /api/v1/servers — Server mgmt        │                          │
│  │  /api/v1/vms     — vSphere ops        │                          │
│  │  /api/v1/glpi    — GLPI proxy         │                          │
│  │  /api/v1/network — Network center     │                          │
│  │  /api/v1/printers— Printer mgmt       │                          │
│  │  /api/v1/audit   — Audit logs         │                          │
│  │  /api/v1/talk    — Mr. Hat quotes     │                          │
│  │                                       │                          │
│  │  WebSocket: /ws/events                │                          │
│  │  (real-time alerts, scan progress)    │                          │
│  └───────┬───────────────┬───────────────┘                          │
│          │               │                                          │
│  ┌───────▼───────┐ ┌────▼──────────────┐ ┌──────────────────────┐  │
│  │ Service Layer │ │ Background Workers│ │ Notification Service │  │
│  │ (reuse from   │ │ Celery / ARQ      │ │ Firebase FCM         │  │
│  │  bot/services)│ │                   │ │ APNs                 │  │
│  │               │ │ - Network scans   │ │                      │  │
│  │ ADService     │ │ - Enrichment      │ │ Push: alerts,        │  │
│  │ GLPIService   │ │ - DB maintenance  │ │ scan results,        │  │
│  │ VCenterSvc    │ │ - Printer alerts  │ │ AD events            │  │
│  │ NetworkScan   │ │ - Audit export    │ │                      │  │
│  │ PrinterMon    │ │                   │ │                      │  │
│  └───────┬───────┘ └────┬──────────────┘ └──────────────────────┘  │
│          │              │                                           │
│  ┌───────▼──────────────▼───────────────────────────────────────┐   │
│  │                    DATA LAYER                                │   │
│  │                                                              │   │
│  │  ┌────────────┐  ┌──────────┐  ┌──────────┐  ┌───────────┐ │   │
│  │  │ PostgreSQL │  │  Redis   │  │ Windows  │  │ External  │ │   │
│  │  │            │  │          │  │ Server   │  │ APIs      │ │   │
│  │  │ - users    │  │ - cache  │  │          │  │           │ │   │
│  │  │ - audit    │  │ - sessions│ │ - AD/PS  │  │ - GLPI    │ │   │
│  │  │ - network  │  │ - rate   │  │ - WinRM  │  │ - vCenter │ │   │
│  │  │ - settings │  │   limits │  │          │  │           │ │   │
│  │  └────────────┘  └──────────┘  └──────────┘  └───────────┘ │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  Telegram Bot (PRESERVED — backwards compatible)             │   │
│  │  aiogram 3.x → calls same Service Layer                     │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                     │
│                    Windows Server (on-premise)                       │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 4. Стек технологий

### 4.1 Mobile Client

| Компонент | Технология | Обоснование |
|-----------|-----------|-------------|
| **Framework** | **Kotlin Multiplatform (KMP)** | Общая бизнес-логика iOS/Android, нативный UI |
| **Android UI** | Jetpack Compose | Modern declarative UI, Material 3 |
| **iOS UI** | SwiftUI | Нативный UX для Apple-экосистемы |
| **Shared Module** | KMP shared | Модели, сетевой слой, кэш, валидация |
| **Networking** | Ktor Client (KMP) | Мультиплатформенный HTTP + WebSocket |
| **Local DB** | SQLDelight (KMP) | Offline-first, типобезопасные SQL-запросы |
| **DI** | Koin (KMP) | Лёгкий DI, поддержка KMP |
| **Auth storage** | Keychain (iOS) / EncryptedSharedPrefs (Android) | Безопасное хранение токенов |
| **Push** | Firebase FCM + APNs | Стандарт для push-уведомлений |
| **Biometrics** | BiometricPrompt (Android) / LocalAuthentication (iOS) | Корпоративная безопасность |

**Альтернатива (если команда меньше):** Flutter с единой кодовой базой. Потеря в нативности, выигрыш в скорости разработки.

### 4.2 Backend API

| Компонент | Технология | Обоснование |
|-----------|-----------|-------------|
| **Framework** | **FastAPI** (Python 3.11+) | Уже есть Python-экспертиза, async, auto-docs |
| **Auth** | JWT + LDAP bind (AD) | Корпоративная SSO через AD |
| **ORM** | SQLAlchemy 2.0 + alembic | Миграции, async support |
| **DB** | PostgreSQL 16 | Замена SQLite для многопользовательского режима |
| **Cache** | Redis 7 | Сессии, rate limiting, кэш AD-запросов |
| **Task Queue** | ARQ (async Redis queue) | Фоновые задачи (scans, enrichment) |
| **WebSocket** | FastAPI WebSocket | Real-time events |
| **Push Service** | Firebase Admin SDK | Серверные push-уведомления |
| **API Gateway** | Traefik | TLS termination, rate limiting, routing |
| **Docs** | OpenAPI 3.1 (auto) | Автогенерация из FastAPI |

### 4.3 DevOps / Infrastructure

| Компонент | Технология | Обоснование |
|-----------|-----------|-------------|
| **Containers** | Docker + Docker Compose | Единообразная среда |
| **Orchestration** | Docker Swarm (или K3s) | Масштаб для on-premise |
| **CI/CD** | GitLab CI / GitHub Actions | Автосборка, тесты, деплой |
| **Monitoring** | Prometheus + Grafana | Метрики API, серверов |
| **Logging** | Loki + Promtail | Централизованные логи |
| **Secrets** | HashiCorp Vault (или SOPS) | Хранение AD/vCenter credentials |
| **Mobile CI** | Fastlane | Автоматическая сборка iOS/Android |
| **MDM Distribution** | Корпоративный MDM / TestFlight + Internal Testing | Внутреннее распространение |

---

## 5. Маппинг модулей: Bot → API → Mobile

### 5.1 Переиспользование кода

Ключевой принцип: **сервисный слой бота переиспользуется напрямую**.

```
bot/services/ad_service.py      → api/services/ad_service.py      (REUSE)
bot/services/ad_users.py        → api/services/ad_users.py        (REUSE)
bot/services/ad_groups.py       → api/services/ad_groups.py       (REUSE)
bot/services/ad_servers.py      → api/services/ad_servers.py      (REUSE)
bot/services/ad_computers.py    → api/services/ad_computers.py    (REUSE)
bot/services/ad_gpo.py          → api/services/ad_gpo.py          (REUSE)
bot/services/glpi_service.py    → api/services/glpi_service.py    (REUSE)
bot/services/vcenter_service.py → api/services/vcenter_service.py (REUSE)
bot/services/network_scan.py    → api/services/network_scan.py    (REUSE)
bot/services/network_inventory.py → api/services/network_inventory.py (REUSE)
bot/services/printer_monitor.py → api/services/printer_monitor.py (REUSE)
bot/services/audit_log.py       → api/services/audit_log.py       (REUSE)
bot/services/powershell_runner.py → api/services/powershell_runner.py (REUSE)

scripts/*.ps1                   → scripts/*.ps1                   (AS-IS)

bot/models/schemas.py           → api/models/schemas.py           (REUSE + extend)
config/settings.py              → api/config/settings.py          (REUSE + extend)
```

### 5.2 Маппинг функциональности

| Telegram Handler | API Endpoint | Mobile Screen |
|-----------------|--------------|---------------|
| `/start`, `/menu` | — | **Dashboard** (сводка) |
| `/domain` | `GET /api/v1/domains` | Domain Picker (settings) |
| `/userinfo <login>` | `GET /api/v1/users/{login}` | **User Card** |
| `/search <query>` | `GET /api/v1/users?q=...` | **Search** (instant) |
| `/allusers` | `GET /api/v1/users?page=&limit=` | **Users List** (infinite scroll) |
| `/adduser` (FSM) | `POST /api/v1/users` | **Create User** (form) |
| `/resetpw <login>` | `POST /api/v1/users/{login}/reset-password` | User Card → Action |
| `/disableuser` | `PATCH /api/v1/users/{login}/disable` | User Card → Action |
| `/enableuser` | `PATCH /api/v1/users/{login}/enable` | User Card → Action |
| `/unlockuser` | `PATCH /api/v1/users/{login}/unlock` | User Card → Action |
| `/setdescription` | `PATCH /api/v1/users/{login}` | User Card → Edit |
| `/sessions <login>` | `GET /api/v1/users/{login}/sessions` | User Card → Sessions Tab |
| `/favorites` | `GET /api/v1/favorites` | **Favorites** (pinned) |
| `/groups` | `GET /api/v1/groups?q=...` | **Groups List** |
| `/addtogroup` | `POST /api/v1/groups/{name}/members` | Group Card → Add |
| `/removefromgroup` | `DELETE /api/v1/groups/{name}/members/{login}` | Group Card → Remove |
| `/groupmembers` | `GET /api/v1/groups/{name}/members` | **Group Card** |
| `/domainadmins` | `GET /api/v1/groups/domain-admins/members` | Group Card |
| `/gpolist` | `GET /api/v1/gpo` | **GPO List** |
| `/gpoinfo <name>` | `GET /api/v1/gpo/{name}` | **GPO Card** |
| `/servers` | `GET /api/v1/servers` | **Servers List** |
| `/vms` | `GET /api/v1/vms?dc=...&host=...` | **VMs** (tree nav) |
| VM power ops | `POST /api/v1/vms/{id}/power` | VM Card → Actions |
| VM snapshots | `GET/POST/DELETE /api/v1/vms/{id}/snapshots` | VM Card → Snapshots |
| `/glpi` | `GET /api/v1/glpi/tickets` | **GLPI Hub** |
| `/kb` | `GET /api/v1/glpi/kb?q=...` | **Knowledge Base** |
| `/net` | `GET /api/v1/network/hosts` | **Network Center** |
| Network scan | `POST /api/v1/network/scans` | Scan → Progress (WS) |
| Host card | `GET /api/v1/network/hosts/{id}` | **Host Card** (enriched) |
| `/printers` | `GET /api/v1/printers` | **Printers** |
| Printer jobs | `GET /api/v1/printers/{name}/jobs` | Printer Card → Jobs |
| Spooler control | `POST /api/v1/printers/{name}/spooler` | Printer Card → Control |
| `/talk` | `GET /api/v1/talk/random` | **Mr. Hat Widget** |
| `/health` | `GET /api/v1/health` | Settings → Health |
| `/debug` | `GET /api/v1/logs` | Settings → Logs |
| Audit log | `GET /api/v1/audit?page=&filter=` | **Audit Trail** |

---

## 6. Авторизация и безопасность

### 6.1 Поток авторизации

```
Mobile App                   API Gateway              FastAPI Backend          AD/LDAP
    │                            │                         │                     │
    │  1. POST /auth/login       │                         │                     │
    │  {username, password}      │                         │                     │
    │  ──────────────────────▸   │  ───────────────────▸   │                     │
    │                            │                         │  2. LDAP Bind       │
    │                            │                         │  ─────────────────▸  │
    │                            │                         │  ◂─────────────────  │
    │                            │                         │  3. Get user groups  │
    │                            │                         │  ─────────────────▸  │
    │                            │                         │  ◂─────────────────  │
    │                            │                         │                     │
    │  4. {access_token,         │  ◂───────────────────   │                     │
    │      refresh_token,        │                         │                     │
    │      role, expires_in}     │                         │                     │
    │  ◂──────────────────────   │                         │                     │
    │                            │                         │                     │
    │  5. GET /users (Bearer)    │                         │                     │
    │  ──────────────────────▸   │  6. Verify JWT ──────▸  │                     │
    │                            │     Check role           │                     │
    │  ◂──────────────────────   │  ◂───────────────────   │                     │
```

### 6.2 Роли (сохраняем модель из бота)

```python
class UserRole(str, Enum):
    VIEWER   = "viewer"      # Только просмотр (новая роль для мобилки)
    OPERATOR = "operator"    # Поиск, информация, KB
    ADMIN    = "admin"       # + сброс пароля, блокировка/разблокировка
    SUPERADMIN = "superadmin"  # + создание пользователей, управление группами, VM ops
```

Маппинг ролей определяется по членству в AD-группах:
- `IT-MrHat-Superadmins` → SUPERADMIN
- `IT-MrHat-Admins` → ADMIN  
- `IT-MrHat-Operators` → OPERATOR
- `IT-Department` → VIEWER

### 6.3 Безопасность

| Мера | Реализация |
|------|-----------|
| Transport | TLS 1.3, certificate pinning в мобилке |
| Auth tokens | JWT (RS256), access 15min, refresh 7d |
| Token storage | iOS Keychain / Android EncryptedSharedPrefs |
| Biometrics | Разблокировка приложения + подтверждение опасных операций |
| Rate limiting | Redis-based, per-user, per-endpoint |
| Input validation | Pydantic models (backend) + shared validators (KMP) |
| Audit | Каждое действие логируется с user_id, IP, timestamp |
| AD credentials | Никогда не на клиенте. Backend-only через Vault |
| PowerShell injection | Сохраняем SAFE_PATTERNS из PowerShellRunner |
| Session management | Revocable refresh tokens, device tracking |

---

## 7. Экраны мобильного приложения

### 7.1 Навигация

```
┌─────────────────────────────────────────────┐
│              Bottom Navigation               │
│                                             │
│  🏠 Dashboard  │  👤 AD  │  🖥 Infra  │  ⚙ More │
└─────────┬──────┴────┬────┴─────┬──────┴────┬──┘
          │           │          │           │
          ▼           ▼          ▼           ▼
     Dashboard     AD Hub     Infra Hub    More
     - Quick       - Users    - Servers    - GLPI
       actions     - Groups   - VMs        - Network
     - Alerts      - GPO      - Printers   - Audit
     - Mr. Hat     - Search                - Settings
       widget      - Create                - Mr. Hat
     - Health                              - Health
```

### 7.2 Ключевые экраны

**Dashboard:**
- Карточки: активных пользователей, заблокированных, серверов online, VM running
- Последние действия (audit tail)
- Критические алерты (новые хосты в сети, printer queue overflow)
- Mr. Hat quote of the day

**AD Users:**
- Поиск с debounce (реалтайм)
- Infinite scroll
- User Card: полная информация + inline actions (reset password, disable, groups)
- Swipe actions: quick reset password, quick disable

**AD User Card:**
- Tabs: Info | Groups | Sessions | Audit
- Action Sheet: Reset Password, Enable/Disable, Unlock, Edit Description, Add to Group
- Подтверждение опасных операций через биометрию

**Servers:**
- Список с индикаторами статуса
- Server Card: users, events, reboot button
- Pull-to-refresh

**VMs (vSphere):**
- Tree: Datacenter → Host → VMs
- VM Card: status, CPU/RAM, power actions, snapshots
- Real-time status updates через WebSocket

**Network Center:**
- Карта хостов по сегментам
- Host Card с enrichment (AD/GLPI/vCenter/DNS)
- Запуск сканирования с progress bar (WebSocket)

**Printers:**
- Список принтеров со статусом
- Printer Card: очередь, управление spooler
- Alerts при переполнении очереди

---

## 8. Offline и кэширование

### 8.1 Стратегия

```
┌─────────────────────────────────────────────────┐
│  Cache Layer (SQLDelight on device)             │
│                                                 │
│  ┌──────────────┐  ┌──────────────────────────┐ │
│  │  Online Mode │  │  Offline Mode            │ │
│  │              │  │                          │ │
│  │  API → Cache │  │  Cache → UI             │ │
│  │  → UI        │  │  (stale indicator)      │ │
│  │              │  │                          │ │
│  │  Write ops   │  │  Write ops queued       │ │
│  │  → API       │  │  → Sync when online     │ │
│  └──────────────┘  └──────────────────────────┘ │
└─────────────────────────────────────────────────┘
```

### 8.2 Что кэшируется

| Данные | TTL | Offline доступ |
|--------|-----|---------------|
| Список пользователей | 5 min | Да (stale) |
| User card | 5 min | Да (stale) |
| Группы | 10 min | Да |
| GPO список | 30 min | Да |
| Серверы | 2 min | Да (stale) |
| VMs | 2 min | Да (stale) |
| Network hosts | 5 min | Да |
| KB articles | 1 hour | Да |
| Audit log | No cache | Нет |
| Mr. Hat quotes | 1 day | Да (10 заранее) |

---

## 9. Push-уведомления

### 9.1 Типы уведомлений

| Событие | Канал | Приоритет |
|---------|-------|----------|
| Новый хост в сети | Push + In-App | High |
| Printer queue > threshold | Push | High |
| AD account locked out | Push | High |
| Scan completed | In-App | Normal |
| Enrichment report ready | In-App | Low |
| Scheduled maintenance | Push | Normal |
| Mr. Hat daily quote | Push (opt-in) | Low |

### 9.2 Архитектура Push

```
Backend Event ──▸ Notification Service ──▸ Firebase FCM ──▸ Android
                                      └──▸ APNs        ──▸ iOS
```

Пользователь настраивает подписки через Settings → Notifications.

---

## 10. Структура проекта

```
mr-hat-mobile/
├── backend/                          # FastAPI Backend
│   ├── api/
│   │   ├── __init__.py
│   │   ├── main.py                   # FastAPI app factory
│   │   ├── config/
│   │   │   ├── settings.py           # Extended from bot config
│   │   │   └── constants.py
│   │   ├── auth/
│   │   │   ├── ldap.py               # AD LDAP authentication
│   │   │   ├── jwt.py                # JWT token management
│   │   │   └── dependencies.py       # FastAPI auth dependencies
│   │   ├── routers/
│   │   │   ├── auth.py               # POST /auth/login, /auth/refresh
│   │   │   ├── users.py              # /users CRUD
│   │   │   ├── groups.py             # /groups management
│   │   │   ├── servers.py            # /servers
│   │   │   ├── vms.py                # /vms (vSphere)
│   │   │   ├── glpi.py               # /glpi proxy
│   │   │   ├── network.py            # /network center
│   │   │   ├── printers.py           # /printers
│   │   │   ├── audit.py              # /audit
│   │   │   ├── talk.py               # /talk (Mr. Hat)
│   │   │   └── health.py             # /health
│   │   ├── services/                  # REUSED FROM bot/services/
│   │   │   ├── ad_service.py
│   │   │   ├── ad_users.py
│   │   │   ├── ad_groups.py
│   │   │   ├── glpi_service.py
│   │   │   ├── vcenter_service.py
│   │   │   ├── network_scan.py
│   │   │   ├── printer_monitor.py
│   │   │   ├── powershell_runner.py
│   │   │   └── ...
│   │   ├── models/
│   │   │   ├── schemas.py            # Extended Pydantic models
│   │   │   ├── db.py                 # SQLAlchemy models
│   │   │   └── responses.py          # API response wrappers
│   │   ├── workers/
│   │   │   ├── scanner.py            # Background network scans
│   │   │   ├── enrichment.py         # Host enrichment
│   │   │   ├── maintenance.py        # DB maintenance
│   │   │   └── notifications.py      # Push notification dispatcher
│   │   └── websocket/
│   │       ├── events.py             # WS event manager
│   │       └── handlers.py           # WS message handlers
│   ├── scripts/                       # PowerShell scripts (AS-IS)
│   ├── migrations/                    # Alembic migrations
│   ├── tests/
│   ├── Dockerfile
│   └── requirements.txt
│
├── telegram-bot/                      # PRESERVED Telegram bot
│   ├── bot/                           # Existing bot code
│   ├── config/
│   └── ...                            # Now calls shared services
│
├── mobile/                            # Kotlin Multiplatform
│   ├── shared/                        # KMP shared module
│   │   ├── src/commonMain/
│   │   │   ├── models/                # Shared data models
│   │   │   │   ├── User.kt
│   │   │   │   ├── Group.kt
│   │   │   │   ├── Server.kt
│   │   │   │   ├── VM.kt
│   │   │   │   ├── NetworkHost.kt
│   │   │   │   └── ...
│   │   │   ├── network/               # API client (Ktor)
│   │   │   │   ├── ApiClient.kt
│   │   │   │   ├── AuthApi.kt
│   │   │   │   ├── UsersApi.kt
│   │   │   │   ├── GroupsApi.kt
│   │   │   │   ├── ServersApi.kt
│   │   │   │   ├── VmsApi.kt
│   │   │   │   ├── NetworkApi.kt
│   │   │   │   ├── PrintersApi.kt
│   │   │   │   └── WebSocketClient.kt
│   │   │   ├── cache/                 # SQLDelight cache
│   │   │   │   ├── Database.sq
│   │   │   │   └── CacheManager.kt
│   │   │   ├── auth/
│   │   │   │   └── TokenManager.kt
│   │   │   └── di/
│   │   │       └── SharedModule.kt
│   │   ├── src/androidMain/
│   │   └── src/iosMain/
│   │
│   ├── androidApp/
│   │   ├── src/main/
│   │   │   ├── ui/
│   │   │   │   ├── theme/
│   │   │   │   ├── screens/
│   │   │   │   │   ├── DashboardScreen.kt
│   │   │   │   │   ├── LoginScreen.kt
│   │   │   │   │   ├── UsersScreen.kt
│   │   │   │   │   ├── UserDetailScreen.kt
│   │   │   │   │   ├── GroupsScreen.kt
│   │   │   │   │   ├── ServersScreen.kt
│   │   │   │   │   ├── VmsScreen.kt
│   │   │   │   │   ├── NetworkScreen.kt
│   │   │   │   │   ├── PrintersScreen.kt
│   │   │   │   │   ├── GlpiScreen.kt
│   │   │   │   │   ├── AuditScreen.kt
│   │   │   │   │   └── SettingsScreen.kt
│   │   │   │   ├── components/
│   │   │   │   │   ├── MrHatWidget.kt
│   │   │   │   │   ├── StatusBadge.kt
│   │   │   │   │   ├── SearchBar.kt
│   │   │   │   │   └── ConfirmDialog.kt
│   │   │   │   └── navigation/
│   │   │   │       └── AppNavGraph.kt
│   │   │   ├── biometric/
│   │   │   │   └── BiometricAuth.kt
│   │   │   └── notifications/
│   │   │       └── FCMService.kt
│   │   └── build.gradle.kts
│   │
│   └── iosApp/
│       ├── iosApp/
│       │   ├── Views/
│       │   │   ├── DashboardView.swift
│       │   │   ├── LoginView.swift
│       │   │   ├── UsersView.swift
│       │   │   ├── UserDetailView.swift
│       │   │   └── ...
│       │   ├── Biometric/
│       │   │   └── BiometricAuth.swift
│       │   └── Notifications/
│       │       └── PushHandler.swift
│       └── iosApp.xcodeproj
│
├── infrastructure/
│   ├── docker-compose.yml             # Full stack
│   ├── docker-compose.dev.yml         # Dev overrides
│   ├── traefik/
│   │   └── traefik.yml
│   ├── prometheus/
│   │   └── prometheus.yml
│   ├── grafana/
│   │   └── dashboards/
│   ├── .gitlab-ci.yml                 # CI/CD pipeline
│   └── fastlane/                      # Mobile CI
│       ├── Fastfile
│       └── Matchfile
│
└── docs/
    ├── API.md                         # OpenAPI reference
    ├── MOBILE_SCREENS.md              # Screen specs
    ├── DEPLOYMENT.md                  # Deployment guide
    └── SECURITY.md                    # Security policy
```

---

## 11. API Design — примеры

### 11.1 Аутентификация

```http
POST /api/v1/auth/login
Content-Type: application/json

{
  "username": "jsmith",
  "password": "...",
  "device_id": "uuid-of-device",
  "device_name": "iPhone 15 Pro"
}

→ 200 OK
{
  "access_token": "eyJ...",
  "refresh_token": "eyJ...",
  "expires_in": 900,
  "user": {
    "username": "jsmith",
    "display_name": "Алексеев Максим",
    "role": "superadmin",
    "domain": "corp.example.com"
  }
}
```

### 11.2 Пользователи AD

```http
GET /api/v1/users?q=иванов&domain=corp.example.com&page=1&limit=20
Authorization: Bearer eyJ...

→ 200 OK
{
  "items": [
    {
      "sam_account_name": "ivanov.i",
      "display_name": "Иванов Иван",
      "email": "ivanov.i@corp.example.com",
      "enabled": true,
      "locked_out": false,
      "last_logon": "2026-02-11T08:30:00Z",
      "groups": ["IT-Department", "VPN-Users"],
      "ou": "OU=IT,OU=Users,DC=lm,DC=local"
    }
  ],
  "total": 3,
  "page": 1,
  "pages": 1
}
```

### 11.3 Операции с пользователем

```http
POST /api/v1/users/ivanov.i/reset-password
Authorization: Bearer eyJ...
X-Biometric-Verified: true

→ 200 OK
{
  "success": true,
  "new_password": "xK9#mPq2Lw!nR4",
  "must_change": true
}
```

### 11.4 WebSocket — real-time events

```
WS /ws/events?token=eyJ...

← {"type": "network.new_host", "data": {"ip": "10.0.1.55", "mac": "AA:BB:CC:DD:EE:FF"}}
← {"type": "scan.progress", "data": {"scan_id": "abc123", "percent": 45}}
← {"type": "printer.alert", "data": {"printer": "HP-3F", "jobs": 15}}
← {"type": "ad.lockout", "data": {"username": "petrov.a", "source": "DC01"}}
```

---

## 12. План миграции

### Phase 1: Backend API (4-6 недель)

```
Неделя 1-2: Фундамент
├── FastAPI project scaffold
├── PostgreSQL + Redis setup
├── JWT auth + LDAP bind
├── Role-based middleware
└── Health + audit endpoints

Неделя 3-4: Core AD API
├── Extract bot/services/ into shared package
├── /users CRUD endpoints
├── /groups endpoints
├── /gpo endpoints
└── OpenAPI docs + tests

Неделя 5-6: Extended APIs
├── /servers, /vms endpoints
├── /network, /printers endpoints
├── /glpi proxy
├── WebSocket events
└── Push notification service
```

### Phase 2: Mobile MVP (6-8 недель)

```
Неделя 1-2: KMP Foundation
├── Project setup (KMP + Android + iOS)
├── Shared models + API client
├── Auth flow + token management
├── SQLDelight cache layer
└── Login screen (both platforms)

Неделя 3-4: Core Screens
├── Dashboard
├── Users list + search
├── User detail card
├── Groups list + detail
└── Navigation structure

Неделя 5-6: Extended Screens
├── Servers
├── VMs (vSphere)
├── Network center
├── Printers
├── GLPI / Knowledge Base
└── Audit trail

Неделя 7-8: Polish
├── Push notifications
├── Biometric auth
├── Offline mode
├── Error handling + edge cases
├── Mr. Hat widget
└── Internal beta distribution
```

### Phase 3: Production (2-3 недели)

```
├── Security audit
├── Performance testing
├── MDM distribution setup
├── Monitoring dashboards (Grafana)
├── Documentation
├── Telegram bot updated to use shared services
└── Go-live for IT department
```

---

## 13. Docker Compose (Production)

```yaml
# infrastructure/docker-compose.yml
version: "3.9"

services:
  traefik:
    image: traefik:v3.0
    ports:
      - "443:443"
      - "80:80"
    volumes:
      - ./traefik/traefik.yml:/etc/traefik/traefik.yml
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - certs:/etc/certs

  api:
    build: ../backend
    environment:
      - DATABASE_URL=postgresql://mrhat:${DB_PASSWORD}@postgres:5432/mrhat
      - REDIS_URL=redis://redis:6379/0
      - AD_DOMAIN=corp.example.com
      - AD_SERVER=corp.example.com
      - JWT_SECRET=${JWT_SECRET}
    depends_on:
      - postgres
      - redis
    labels:
      - "traefik.http.routers.api.rule=Host(`api.mrhat.corp.example.com`)"
      - "traefik.http.routers.api.tls=true"

  worker:
    build: ../backend
    command: arq api.workers.WorkerSettings
    environment:
      - REDIS_URL=redis://redis:6379/0
    depends_on:
      - redis

  telegram-bot:
    build: ../telegram-bot
    environment:
      - BOT_TOKEN=${BOT_TOKEN}
      - API_BASE_URL=http://api:8000
    depends_on:
      - api

  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: mrhat
      POSTGRES_USER: mrhat
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data

  redis:
    image: redis:7-alpine
    volumes:
      - redisdata:/data

  prometheus:
    image: prom/prometheus:latest
    volumes:
      - ./prometheus/prometheus.yml:/etc/prometheus/prometheus.yml

  grafana:
    image: grafana/grafana:latest
    environment:
      - GF_SECURITY_ADMIN_PASSWORD=${GRAFANA_PASSWORD}
    volumes:
      - grafanadata:/var/lib/grafana

volumes:
  pgdata:
  redisdata:
  grafanadata:
  certs:
```

---

## 14. Метрики успеха

| Метрика | Текущее (Telegram) | Целевое (Mobile) |
|---------|-------------------|------------------|
| Время отклика UI | 1-3s (Telegram API) | < 500ms |
| Offline работа | Нет | Да (read-only) |
| Одновременных пользователей | ~6 (whitelist) | Весь IT-отдел |
| Push-уведомления | Нет | < 5s delivery |
| Биометрия | Нет | Да |
| Поиск пользователей | Cmd → ждать | Instant (debounce) |
| Создание пользователя | 6+ шагов FSM | 1 форма |
| Audit trail доступность | /debug (superadmin) | Всем по ролям |
| Мистер Шляпа | /talk | Виджет на Dashboard |

---

## 15. Риски и митигация

| Риск | Вероятность | Влияние | Митигация |
|------|------------|---------|----------|
| PowerShell на Windows-only | Высокая | Высокое | Backend остаётся на Windows Server. API проксирует. |
| AD latency | Средняя | Среднее | Redis cache + optimistic UI |
| Telegram bot downtime при миграции | Низкая | Высокое | Bot и API работают параллельно, shared services |
| iOS/Android feature parity | Средняя | Среднее | KMP shared module покрывает 70%+ логики |
| Корпоративный firewall | Средняя | Высокое | On-premise deployment, VPN support, cert pinning |
| Single point of failure (Windows Server) | Высокая | Критичное | Health checks, alerts, fallback messaging |

---

## 16. Решение: что остаётся, что меняется

| Компонент | Статус |
|-----------|--------|
| `bot/services/*.py` | **ПЕРЕИСПОЛЬЗУЕТСЯ** — ядро бизнес-логики |
| `scripts/*.ps1` | **БЕЗ ИЗМЕНЕНИЙ** — PowerShell скрипты |
| `bot/models/schemas.py` | **РАСШИРЯЕТСЯ** — добавляются API response models |
| `config/settings.py` | **РАСШИРЯЕТСЯ** — JWT, PostgreSQL, Redis settings |
| `bot/handlers/*.py` | **ОСТАЁТСЯ** — Telegram bot продолжает работать |
| `bot/middlewares/*.py` | **ОСТАЁТСЯ** — для Telegram; API получает свои middleware |
| SQLite `audit.db` | **МИГРИРУЕТ** → PostgreSQL |
| FSM MemoryStorage | **МИГРИРУЕТ** → Redis (уже подготовлено в settings) |
| Авторизация по Telegram ID | **ДОПОЛНЯЕТСЯ** → JWT + AD LDAP |

---

*"Гаррисон, я наконец-то получил нормальный UI. Больше никаких 64 байт на callback."* — Mr. Hat
