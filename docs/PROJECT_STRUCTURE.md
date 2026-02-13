# 🏗️ Структура проекта Мистера Шляпы

## 📁 Обзор директорий

```
ad_bot/                          🎩 Корень проекта
│
├── bot/                         🤖 Код бота
│   ├── __init__.py
│   ├── main.py                  ⚡ Точка входа
│   ├── constants.py             🆕 Константы приложения
│   │
│   ├── handlers/                📥 Обработчики команд
│   │   ├── __init__.py
│   │   ├── start.py             /start, /help, /menu
│   │   ├── user_management.py   👤 Управление пользователями (1028 строк)
│   │   ├── group_management.py  👥 Управление группами
│   │   ├── server_management.py 🖥️ Управление серверами
│   │   ├── printer_management.py🖨️ Принтеры и очереди
│   │   ├── network_management.py🌐 Сеть (сканы/инвентарь)
│   │   ├── search.py            🔍 Поиск пользователей
│   │   ├── ad_info.py           ℹ️ Информация о домене
│   │   ├── vmware_management.py 🔮 VMware vCenter
│   │   ├── glpi_kb.py           📚 GLPI (1478 строк)
│   │   ├── talk.py              🎩 Мистер Шляпа говорит
│   │   ├── cheat.py             🕶️ Админские команды
│   │   └── tegridy_farms.py     🌱 Управление ботами
│   │
│   ├── middlewares/             🛡️ Middleware слой
│   │   ├── __init__.py
│   │   ├── base.py              🆕 Базовые классы
│   │   ├── auth.py              ♻️ Авторизация (рефакторинг)
│   │   └── rate_limit.py        ⏱️ Ограничение запросов
│   │
│   ├── services/                🔧 Бизнес-логика
│   │   ├── __init__.py
│   │   ├── ad_service.py        📋 Active Directory (425 строк)
│   │   ├── ad_computers.py      🖥️ AD компьютеры (обогащение хостов)
│   │   ├── powershell_runner.py 💻 PowerShell wrapper
│   │   ├── vcenter_service.py   🔮 VMware API
│   │   ├── glpi_service.py      📚 GLPI API
│   │   ├── glpi_assignments.py  🎭 Игровые назначения в GLPI
│   │   ├── network_inventory.py 🌐 База хостов/сегментов
│   │   ├── network_scan.py      🧭 Сканирование сети
│   │   ├── network_alerts.py    📣 Автоскан и отчёты
│   │   ├── printer_monitor.py   🖨️ Мониторинг принтеров
│   │   ├── audit_notifier.py    📝 Аудит действий
│   │   └── favorites.py         ⭐ Избранные пользователи
│   │
│   ├── models/                  📦 Pydantic модели
│   │   ├── __init__.py
│   │   └── schemas.py           ADUser, ADGroup, OperationResult
│   │
│   └── utils/                   🛠️ Утилиты
│       ├── __init__.py          ✏️ Обновлён
│       ├── callback_parser.py   🆕 Парсинг callback_data
│       ├── callback_helpers.py  🆕 Вспомогательные функции
│       ├── cache.py             💾 TTL кэш
│       ├── confirmation.py      ✅ Подтверждения действий
│       └── helpers.py           🔧 Форматирование и валидация
│
├── config/                      ⚙️ Конфигурация
│   ├── __init__.py
│   ├── settings.py              📋 Настройки из .env
│   └── constants.py             🆕 Константы приложения
│
├── scripts/                     📜 PowerShell скрипты
│   ├── add_user.ps1
│   ├── disable_user.ps1
│   ├── get_user.ps1
│   ├── get_computer.ps1         🆕 Компьютеры AD
│   ├── search_users.ps1
│   └── ... (~35 скриптов)
│
├── data/                        💾 База данных
│   ├── audit.db                 SQLite БД
│   ├── bot.log                  Логи
│   ├── network_inventory.db     🆕 Инвентарь сети
│   └── network_scans/           🆕 Снимки сканов
│
├── tests/                       🧪 Тесты
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_ad_service.py
│   ├── test_helpers.py
│   └── test_powershell_runner.py
│
├── docs/                        📚 Документация 🆕
│   ├── README.md                Навигация
│   ├── MR_HAT_CHRONICLES.md     🎩 История рефакторинга
│   ├── REFACTORING_PLAN.md      План на 6 фаз
│   ├── NEXT_STEPS.md            Инструкции для продолжения
│   ├── QUICK_SUMMARY.md         Краткая сводка
│   ├── SESSION_REPORT_2026-02-10.md Отчёт о сессии
│   ├── REFACTORING_SUMMARY.md   Итоговая сводка
│   └── PROJECT_STRUCTURE.md     ← Этот файл
│
├── .env                         🔐 Секреты (не в git)
├── .env.example                 📝 Шаблон конфигурации
├── .gitignore
├── requirements.txt             📦 Зависимости Python
├── README.md                    ✏️ Обновлён
├── CHANGELOG.md                 🆕 История изменений
├── run_bot.bat                  🚀 Запуск бота
└── start_bot.bat
```

---

## 🎯 Ключевые модули

### Handlers (обработчики команд)

| Файл | LOC | Ответственность | Статус |
|------|-----|-----------------|--------|
| `start.py` | ~100 | /start, /help, /menu, /domain | ✅ OK |
| `user_management.py` | 1028 | Пользователи AD | ⚠️ Требует разбиения |
| `group_management.py` | ~400 | Группы AD | ✅ OK |
| `server_management.py` | ~892 | Серверы | ⚠️ Можно оптимизировать |
| `printer_management.py` | ~350 | Принтеры и очереди | ✅ OK |
| `network_management.py` | ~900 | Сеть, инвентарь, обогащение | ✅ Активное развитие |
| `glpi_kb.py` | 1478 | GLPI | ⚠️ Требует разбиения |

### Services (бизнес-логика)

| Файл | LOC | Ответственность | Статус |
|------|-----|-----------------|--------|
| `ad_service.py` | 425 | Все операции AD | ⚠️ God Object, разбить |
| `ad_computers.py` | ~80 | Получение данных ПК из AD | ✅ OK |
| `powershell_runner.py` | 220 | Выполнение PS скриптов | ✅ OK |
| `vcenter_service.py` | ~300 | VMware API | ✅ OK |
| `glpi_service.py` | 563 | GLPI API | ✅ OK |
| `glpi_assignments.py` | ~220 | Игровые назначения | ✅ OK |
| `network_inventory.py` | ~280 | База хостов/тегов | ✅ OK |
| `network_scan.py` | ~300 | Запуск сканов | ✅ OK |
| `network_alerts.py` | ~260 | Автоскан + отчёты | ✅ OK |
| `printer_monitor.py` | ~230 | Мониторинг принтеров | ✅ OK |
| `favorites.py` | 160 | Избранное | ✅ OK |

### Utils (утилиты)

| Файл | LOC | Ответственность | Статус |
|------|-----|-----------------|--------|
| `helpers.py` | 224 | Валидация, форматирование | ✅ OK |
| `cache.py` | 137 | TTL кэш | ⚠️ Race condition |
| `callback_parser.py` | 135 | Парсинг callbacks | 🆕 Новый |
| `confirmation.py` | ~50 | Подтверждения | ✅ OK |

---

## 🔄 Зависимости между модулями

```
handlers → services → powershell_runner → PowerShell scripts
    ↓
middlewares (auth, rate_limit)
    ↓
models (schemas)
    ↓
utils (helpers, cache, callback_parser)
    ↓
config (settings, constants)
```

**Принцип:** Зависимости идут сверху вниз, циклических зависимостей нет.

---

## 📊 Размеры модулей (Top 5 самых больших)

| Файл | Строк | Проблема? | План |
|------|-------|-----------|------|
| `glpi_kb.py` | 1478 | ⚠️ Да | Разбить на модули (Фаза 3) |
| `user_management.py` | 1028 | ⚠️ Да | Разбить на модули (Фаза 3) |
| `server_management.py` | 892 | ⚠️ Пограничный | Оптимизировать |
| `network_management.py` | ~900 | ✅ OK | Продолжить развитие |
| `glpi_service.py` | 563 | ✅ OK | Оставить как есть |

---

## 🎓 Как добавить новую команду?

### Пример: Добавить `/whoami`

**1. Создать handler**
```python
# bot/handlers/whoami.py
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

router = Router(name="whoami")

@router.message(Command("whoami"))
async def cmd_whoami(message: Message):
    user = message.from_user
    await message.answer(
        f"Ваш ID: {user.id}\n"
        f"Имя: {user.full_name}"
    )
```

**2. Зарегистрировать в main.py**
```python
from bot.handlers import whoami

# В _build_dispatcher():
dp.include_router(whoami.router)
```

**3. Добавить в меню бота**
```python
await bot.set_my_commands([
    # ... существующие
    BotCommand(command="whoami", description="Кто я?"),
])
```

**4. Написать тест**
```python
# tests/test_whoami.py
async def test_whoami_command():
    # ...
```

---

## 🔐 Уровни доступа

```
┌─────────────────────────────────────┐
│ OWNER (settings.bot.owner_id)       │  Полный доступ + skip audit
├─────────────────────────────────────┤
│ SUPERADMIN                          │  Полный доступ ко всем командам
│ (settings.bot.superadmin_ids)       │
├─────────────────────────────────────┤
│ ALLOWED USERS                       │  Базовый доступ через whitelist
│ (settings.bot.allowed_user_ids)     │
├─────────────────────────────────────┤
│ ALLOWED CHATS                       │  Групповой доступ (все участники)
│ (settings.bot.allowed_chat_ids)     │
├─────────────────────────────────────┤
│ ALLOWED TOPICS                      │  Доступ к конкретным темам форума
│ (settings.bot.allowed_topics)       │
└─────────────────────────────────────┘
```

**Middleware порядок:**
1. `OwnerOnlyMiddleware` (global, outer) — первая линия защиты
2. `RateLimitMiddleware` (global, outer) — защита от флуда
3. `AuthMiddleware` (per-router) — проверка прав на команды

---

## 🎨 Соглашения по коду

### Именование

- **Файлы:** `snake_case.py`
- **Классы:** `PascalCase`
- **Функции:** `snake_case()`
- **Константы:** `UPPER_CASE`
- **Private методы:** `_leading_underscore()`

### Callback data формат

```python
# Формат: "action:payload1:payload2"
"resetpw:ivanov.i"
"srv:abc12345"
"srvus:abc12345:0"

# Использование констант:
CallbackAction.RESET_PASSWORD.with_payload(username)
# → "resetpw:ivanov.i"
```

### FSM states

```python
class OperationFSM(StatesGroup):
    waiting_for_input = State()
    waiting_for_confirmation = State()
```

---

## 📖 Полезные ссылки

- [Aiogram 3.x docs](https://docs.aiogram.dev/en/latest/)
- [Pydantic settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
- [PowerShell AD module](https://learn.microsoft.com/en-us/powershell/module/activedirectory/)

---

*Последнее обновление: 10.02.2026*  
*Мистер Шляпа одобряет эту структуру* 🎩
