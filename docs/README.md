# 📚 Документация Мистера Шляпы

Добро пожаловать в документацию Telegram-бота для управления IT-инфраструктурой!

## 📖 Содержание

### Основные документы

1. **[MR_HAT_CHRONICLES.md](MR_HAT_CHRONICLES.md)** — История изменений и архитектурные решения
   - Changelog всех рефакторингов
   - Архитектурные решения (ADR)
   - Цитаты Мистера Шляпы 🎩

2. **[TESTING_GUIDE.md](TESTING_GUIDE.md)** — Руководство по тестированию
   - Как тестировать изменения
   - Контрольные списки
   - План отката (rollback)

---

## 🚀 Быстрый старт

### Последние изменения (10.02.2026)

#### ✨ Что нового

**Сетевой центр и инвентарь:**
- 🌐 Новый модуль инвентаризации хостов и сегментов
- 🧭 Пресеты сканов + контроль остановки всех сканов
- 🧠 Обогащение хостов из AD/GLPI/vCenter с кэшем
- 🧾 Отчёты по источникам (AD/GLPI/VMware/DNS)

**Принтеры:**
- 🖨️ Мониторинг очередей, статуса и перезапуск спулера
- 📦 Команды управления паузой/возобновлением очередей

**GLPI улучшения:**
- 🎯 Обновлённая навигация, единая логика возврата

**Рефакторинг:**
- ♻️ Устранено дублирование кода в middlewares
- 📦 Создан базовый класс `BaseEventMiddleware`
- 🔧 Добавлен утилита парсинга callback_data
- 📊 Централизованы константы в `bot/constants.py` и `config/constants.py`

#### 🔍 Как попробовать

```bash
# 1. Запустите бота
python -m bot.main

# 2. Откройте Telegram и отправьте:
/network

# 3. Выберите сегмент или категорию хостов
```

---

## 📁 Структура проекта

```
ad_bot/
├── bot/
│   ├── constants.py          # 🆕 Константы для callback actions
│   ├── handlers/             # Обработчики команд
│   │   ├── glpi_kb.py         # 🔧 GLPI (обновлён)
│   │   ├── network_management.py # 🆕 Сеть и инвентарь
│   │   ├── printer_management.py # 🆕 Принтеры
│   │   └── ...
│   ├── middlewares/
│   │   ├── base.py          # 🆕 Базовый класс для middlewares
│   │   ├── auth.py          # ♻️ Рефакторинг
│   │   └── rate_limit.py
│   ├── services/
│   │   ├── glpi_service.py  # 🔧 Обновлён
│   │   ├── network_inventory.py # 🆕 База хостов
│   │   ├── network_alerts.py    # 🆕 Автоскан/отчёты
│   │   ├── ad_computers.py       # 🆕 AD компьютеры
│   │   └── ...
│   └── utils/
│       ├── callback_parser.py # 🆕 Парсинг callback
│       ├── helpers.py
│       └── ...
├── config/
│   ├── constants.py         # 🆕 Константы пагинации
│   └── settings.py
├── docs/                    # 📚 Эта папка!
│   ├── README.md           # Вы здесь
│   ├── MR_HAT_CHRONICLES.md
│   └── TESTING_GUIDE.md
└── scripts/                # PowerShell скрипты
```

Легенда: 🆕 новый | ♻️ рефакторинг | 🔧 обновлён

---

## 🎯 Архитектурные решения

### ADR-001: Базовый класс для middlewares

**Проблема:** Дублирование методов `_extract_user_id()`, `_extract_chat_id()`, `_extract_thread_id()` в двух классах.

**Решение:** Создан `BaseEventMiddleware` с общими методами.

**Результат:**
- ✅ Устранено дублирование ~40 строк кода
- ✅ Единая точка изменения
- ✅ Легче добавлять новые middleware

### ADR-002: Callback parser utility

**Проблема:** Повторяющийся паттерн парсинга `callback.data.split(":")` в 50+ местах.

**Решение:** Создан декоратор `@with_parsed_callback` и утилита `parse_callback()`.

**Результат:**
- ✅ Упрощение кода обработчиков
- ✅ Централизованная валидация
- ✅ Type-safe работа с callback_data

---

## 🛠️ Разработка

### Добавление нового handler

1. Создайте файл в `bot/handlers/my_handler.py`
2. Создайте router:
   ```python
   from aiogram import Router
   router = Router(name="my_feature")
   ```
3. Зарегистрируйте в `bot/main.py`

### Использование callback parser

**Было:**
```python
@router.callback_query(F.data.startswith("action:"))
async def handler(callback: CallbackQuery):
    parts = callback.data.split(":")
    if len(parts) != 2:
        await callback.answer("Ошибка")
        return
    value = parts[1]
    if not validate(value):
        await callback.answer("Неверный формат")
        return
    # ... логика
```

**Стало:**
```python
from bot.utils import with_parsed_callback, ParsedCallback

@router.callback_query(F.data.startswith("action:"))
@with_parsed_callback(min_parts=1, validator=validate)
async def handler(callback: CallbackQuery, state: FSMContext, parsed: ParsedCallback):
    value = parsed.first
    # ... логика
```

---

## 📝 Changelog

Полный changelog смотрите в [MR_HAT_CHRONICLES.md](MR_HAT_CHRONICLES.md)

### [Unreleased] - 10.02.2026

#### 🔧 Fixed
- GLPI меню обновлено, навигация стабилизирована

#### ✨ Added
- Сетевой центр (сканы, инвентарь, автоскан)
- Обогащение хостов из AD/GLPI/vCenter/DNS
- Категории хостов: компьютеры/принтеры/серверы

---

## 📞 Поддержка

**Мистер Шляпа говорит:** *"Если что-то сломалось — не паникуй. Читай логи, проверяй тесты, и помни: я всегда прав."*

### Где искать помощь

1. **Логи:** `data/bot.log`
2. **Тесты:** `pytest tests/`
3. **Документация:** Эта папка `docs/`

---

*Последнее обновление: 10.02.2026, 12:45*