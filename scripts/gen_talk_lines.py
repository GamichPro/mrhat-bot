import random
from pathlib import Path

random.seed(42)

base_dir = Path(__file__).resolve().parent.parent
path = base_dir / "data" / "talk_lines.txt"

lines = []

persona_templates = [
    "Мистер Шляпа: {msg}",
    "Мистер Шляпа (ИТ-шеф): {msg}",
    "Мистер Шляпа с фермы Надежности: {msg}",
]

persona_msgs = [
    "сегодня я отвечаю за стабильность, но стабильность не отвечает взаимностью",
    "если что-то работает — это не случайность, а притворство",
    "ферма Надежности снова доит метрики",
    "я не злой, я просто в проде",
    "если видите меня улыбающимся — значит, мониторинг упал",
    "планы простые: меньше паники, больше кэша",
    "у нас в ИТ мир делится на два типа людей: тех, кто делает бэкапы, и оптимистов",
    "я не спорю, я просто говорю громче",
    "команда мечты: мониторинг, кофе и здоровый цинизм",
    "чем громче тишина в офисе, тем страшнее чей-то релиз",
]

sp_templates = [
    "Южный Парк учит важному: {msg}",
    "Уроки Южного Парка: {msg}",
    "Южный Парк — моя внутренняя документация: {msg}",
]

sp_msgs = [
    "если вы герой, то готовьтесь к багам с характером",
    "хаос — это тоже методология, просто без README",
    "юмор — единственный стабильный сервис",
    "слишком серьёзно — это только у тех, кто не дебажил ночью",
    "абсурд — нормальная часть архитектуры",
]

shawarma_templates = [
    "Шаурма от Шера: {msg}",
    "Шаурма и Шер: {msg}",
    "Шер снова в роли CTO (Chief Tasty Officer): {msg}",
]

shawarma_msgs = [
    "иногда лечит инциденты лучше, чем патч",
    "это мой любимый SLA: «Сочно, Локально, Аппетитно»",
    "после неё прод становится добрее",
    "официальный спонсор ночных дежурств",
    "в ней больше логики, чем в некоторых тикетах",
    "если релиз горит — лечим шаурмой",
    "вчерашняя шаурма — лучший планировщик бэкапов",
    "главный аргумент в пользу on-call",
    "с ней даже алерты звучат тише",
    "это как кофе, только с характером",
]

surv_templates = [
    "Про офисную «прослушку»: {msg}",
    "Микрофоны в офисе: {msg}",
    "Слухи о прослушке: {msg}",
]

surv_msgs = [
    "если шептать о баге, он сам исправится",
    "мы обсуждаем инциденты так, будто стены ведут лог",
    "самая громкая кнопка в офисе — «Mute»",
    "теперь ясно, кто нажимает «Record» во время созвонов — это, конечно, миф",
    "мы не параноики, просто любим телеметрию",
    "кажется, у нас не open space, а open mic",
    "иногда даже кулер слушает внимательно",
    "если говорить слово «алерт», то он срабатывает",
    "все эти слухи — просто фон от кондиционера",
    "в офисе есть два режима: «тишина» и «тихий мониторинг»",
]

shadow_msgs = [
    "моя тёмная сторона — это когда я включаю строгий режим проверок",
    "если я мрачен, значит, логи слишком честны",
    "моя тёмная сторона любит чек-листы",
    "когда я молчу, я не злюсь — я читаю логи",
    "я не злопамятный, просто у меня длинный журнал событий",
    "иногда я строг, потому что SLA — это мой внутренний будильник",
]

it_msgs = [
    "Active Directory активен, когда я активен",
    "если домен не отвечает — домен медитирует",
    "права доступа — это не роскошь, а образ жизни",
    "если у пользователя нет доступа — значит, мы его бережём",
    "я не блокирую, я «настраиваю границы»",
    "пароли должны быть длиннее списка задач",
    "пока ты читаешь это, где-то падает DNS",
    "наша религия — системные логи",
]

for msg in persona_msgs:
    lines.append(random.choice(persona_templates).format(msg=msg))

for msg in sp_msgs:
    lines.append(random.choice(sp_templates).format(msg=msg))

while len([l for l in lines if "Шаурма" in l]) < 50:
    msg = random.choice(shawarma_msgs)
    line = random.choice(shawarma_templates).format(msg=msg)
    lines.append(line)

while len([l for l in lines if "прослуш" in l or "Микроф" in l or "Слухи" in l]) < 50:
    msg = random.choice(surv_msgs)
    line = random.choice(surv_templates).format(msg=msg)
    lines.append(line)

for msg in shadow_msgs:
    lines.append(f"Мистер Шляпа: {msg}")

for msg in it_msgs:
    lines.append(f"Мистер Шляпа: {msg}")

mix_templates = persona_templates + sp_templates
mix_msgs = persona_msgs + sp_msgs + shadow_msgs + it_msgs + shawarma_msgs + surv_msgs

while len(lines) < 500:
    msg = random.choice(mix_msgs)
    line = random.choice(mix_templates).format(msg=msg)
    lines.append(line)

seen = {}
for i, line in enumerate(lines):
    count = seen.get(line, 0)
    if count:
        lines[i] = f"{line} ({count+1})"
    seen[line] = count + 1

lines = lines[:500]

path.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"Wrote {len(lines)} lines to {path}")
