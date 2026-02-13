# 🧪 Руководство по тестированию изменений

## Тестирование GLPI меню

### 1. Проверка меню заявок

1. Запустите бота: `/glpi`
2. Выберите **"📋 Заявки"**
3. Убедитесь, что видите:
   - 🎯 **Мои активные** ← НОВАЯ кнопка
   - 📋 **Все открытые**
   - ✅ **Закрытые**

### 2. Проверка "Мои активные задачи"

1. Нажмите **"🎯 Мои активные"**
2. Должны показаться только заявки:
   - Назначенные на вас
   - Со статусом меньше 5 (не закрытые)

**Ожидаемый результат:**
```
Заявки (Мои активные) — 5, стр. 1/1

  1. Настроить принтер на 3 этаже
      В работе | Средний
  2. Установить ПО на рабочем месте
      Новая | Высокий
  ...
```

### 3. Проверка меню проектов

1. Вернитесь в главное меню: `/glpi`
2. Выберите **"📁 Проекты"**
3. Убедитесь, что видите:
   - 🎯 **Активные проекты** ← НОВАЯ кнопка
   - 📁 **Все проекты**

### 4. Проверка "Активные проекты"

1. Нажмите **"🎯 Активные проекты"**
2. Должны показаться только незавершённые проекты

**Ожидаемый результат:**
```
Активные — 3, стр. 1/1

  1. Миграция сервера — 45%
  2. Внедрение GLPI — 67%
  3. Обновление ИБП — 20%
```

---

## Тестирование рефакторинга middleware

### Проверка работы авторизации

1. Попробуйте использовать бота с неавторизованного аккаунта
2. Должны получить: *"Доступ запрещён..."*

### Проверка импортов

Запустите Python REPL:

```python
from bot.middlewares import BaseEventMiddleware, AuthMiddleware
from bot.middlewares.auth import OwnerOnlyMiddleware

# Проверка наследования
assert issubclass(AuthMiddleware, BaseEventMiddleware)
assert issubclass(OwnerOnlyMiddleware, BaseEventMiddleware)

print("✅ Middleware работают корректно")
```

---

## Тестирование callback парсера

```python
from bot.utils.callback_parser import parse_callback, ParsedCallback
from bot.constants import CallbackAction

# Парсинг callback_data
parsed = parse_callback("resetpw:ivanov.i")
assert parsed.action == "resetpw"
assert parsed.first == "ivanov.i"

# Использование констант
cb = CallbackAction.RESET_PASSWORD.with_payload("ivanov.i")
assert cb == "resetpw:ivanov.i"

print("✅ Callback parser работает корректно")
```

---

## Проверка логов

После внесения изменений проверьте лог файл:

```bash
tail -f data\data\bot.log
```

Убедитесь, что нет ошибок:
- ❌ `ImportError`
- ❌ `AttributeError`
- ❌ `KeyError` в обработчиках

---

## Rollback plan

Если что-то сломалось:

### Откат GLPI изменений

```bash
git checkout HEAD -- bot/handlers/glpi_kb.py
git checkout HEAD -- bot/services/glpi_service.py
```

### Откат рефакторинга

```bash
git checkout HEAD -- bot/middlewares/
git checkout HEAD -- bot/utils/callback_parser.py
git checkout HEAD -- bot/constants.py
```

---

## Контрольный список перед деплоем

- [ ] Бот запускается без ошибок
- [ ] Меню GLPI показывает новые кнопки
- [ ] "Мои активные" фильтрует заявки корректно
- [ ] "Активные проекты" показывает только незавершённые
- [ ] Авторизация работает
- [ ] Нет ошибок в логах
- [ ] Все тесты проходят: `pytest tests/`

---

**Мистер Шляпа говорит:** *"Если тесты зелёные — можно деплоить. Если красные — иди чини, а не лезь на продакшен!"*
