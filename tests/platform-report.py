"""Report current UI batches with optional, explicitly marked historical coverage."""
import csv
import json
from pathlib import Path
import sys
from collections import defaultdict, Counter

root = Path(sys.argv[1]).resolve()
batches = sys.argv[2:] or ["."]
previous = []
if "--previous" in batches:
    split = batches.index("--previous")
    previous, batches = batches[split+1:], batches[:split]
    if not previous or not batches:
        raise ValueError("Both current and historical batches are required")


def load(path):
    return json.loads((root/path).read_text(encoding="utf-8-sig"))


def dump(path, obj):
    (root/path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


audit = load("audit-final.json")
signatures = {"{file}:{line}:{column}".format(**x): x for x in audit["controls"]}
if len(signatures) != len(audit["controls"]):
    raise ValueError("Duplicate or incomplete source identifiers")
titles = {
    "platform-web-policy":"Вкладки, журнал, правила Tor, изоляция профилей и запоздалый ответ Yggdrasil",
    "platform-shell":"Навигация, выбор маршрута, повтор импорта, вложения и конструктор",
    "platform-quotas":"Проверка квоты, закрепление сайта и сбой обновления поручений",
    "platform-queues":"Ограничения очереди, сбой поиска и отмена проверки видео",
    "platform-trust":"Доставка оценок, сброс кода, отзыв очереди и защита от повтора",
    "platform-persona":"Вход, смена пароля, устройства, приглашения и карточка профиля",
    "platform-join":"Точка входа, QR подключения, проверка и отключение камеры",
    "platform-copies":"Синхронизация, проверка копии, просмотр и отмена сохранения",
    "platform-files":"Сбой передачи, проверка копии, пауза, файлы и стикерпаки",
    "platform-stories":"Офлайн-истории, переходы, фото и монтаж звука",
    "platform-groups":"Приглашения, роли, жалобы, голосование и приватность уведомлений",
    "platform-servers":"Модерация, события, доставка вложений после обрыва и восстановление истории",
    "platform-air":"Приглашения в Эфир, звонки, конфликты источников видео и потеря связи",
    "platform-mail-network":"Проверка имени и переноса, поиск через посредника и закрепление ключа",
    "platform-travel-network":"Новинки, радио, скрытие автора, афиша и отзыв доступа к обмену",
    "platform-video-service":"Видеоканалы, серии, подписки, обсуждения и докачка для просмотра офлайн",
    "platform-video-library":"Повтор загрузки, перемотка, буфер обмена и сохранённые видео",
    "platform-draft-conflicts":"Одновременная правка, блокировка вкладки и конфликт импорта",
    "platform-draft-rescue":"Выгрузка исходного и текущего черновика при сбое записи",
    "platform-legacy-layout":"Старые сетки, панель, карточки и дерево блоков",
    "platform-theme-area":"Пагинация записей и переход к шаблону шапки",
    "platform-widget-gestures":"Перенос между ячейками, маркеры, анимация и сброс стилей",
    "platform-share":"CAR, запуск и остановка раздачи через тестовый адаптер",
    "platform-publication":"Подготовка музыки, ошибка записи, очередь и отмена",
    "platform-channel-publish":"От публикации ролика до обновления подписанной карточки",
    "platform-mail-files":"Проверка вложений, срок ссылки, подтверждение копий и лимит",
    "platform-pages":"Страницы, шаблоны, отмена и восстановление версий",
    "platform-library":"Изображения, дубли и сохранность вставленной копии",
    "platform-design":"Текст, классы, границы и эффекты виджетов",
    "platform-interactive":"Карусели, вкладки, поиск по холсту, рейтинг и плейлист",
    "platform-addresses":"Ящики, адреса, ярлыки и запрос без кворума",
    "platform-answer":"Поиск контакта, проверка отпечатка и привязка ключа",
    "platform-recovery":"Запрос восстановления, сброс и три зашифрованные части",
    "platform-lock":"Смена PIN, блокировка и виртуальный ключ WebAuthn",
    "platform-bridges":"Настройки мостов и отложенные ответы тестовой службы",
    "alt-publication-safety":"Ограничения содержимого опубликованной страницы",
    "onion-car-ui":"Сбой получения пакета, проверка CID и разделение профилей",
    "keeper-availability":"Доступность хранителей и ограничение запросов",
    "keeper-playback":"Открытие тестового фильма по частям",
    "private-film":"Закрытый просмотр и перемотка тестового видео в Chromium",
    "private-film-firefox":"Закрытый просмотр и перемотка тестового видео в Firefox",
    "preview-cache":"Срок хранения, вытеснение и сохранность закреплённых копий",
    "platform-switcher":"Поиск, повтор Ctrl+K, переходы и изоляция профилей",
    "platform-storage":"Лимиты хранения, доверенные сети, отмена и повтор после отказа службы",
    "platform-outbox":"Очередь писем, отложенная отправка, отмена и возврат в черновики",
    "platform-settings":"Пары настроек, запись, повторное открытие и изоляция",
    "platform-sections":"Экраны в двух профилях, темах и пяти акцентах",
    "platform-inspect":"Обход кнопок и раскрывающихся меню без оценки бизнес-результата",
    "platform-projects":"Проекты, копии, переименование, экспорт, импорт и удаление",
    "platform-exports":"Повторное открытие HTML, ZIP и проверка CAR по CID",
    "platform-custom-layout":"Свои сетки и секции, от одной до 12 колонок, до 64 ячеек",
    "platform-grids":"13 схем Flexbox и 96 сеток, отмена и вложенные контейнеры",
    "platform-layers":"Перенос слоёв, дублирование и блокировка колонок",
    "platform-bookmarks":"Стартовая страница, вкладки, закладки и удаление публикации",
    "platform-pair":"Эфир по приглашению, черновик, подтверждение и управление устройствами на тестовом интерфейсе",
    "platform-inbox":"Ящик с 14 письмами, массовые операции и корзина",
    "cinema-app":"Кинозал трёх участников на тестовом транспорте",
    "movie-ui":"Дорожки, воспроизведение и адаптация тестового видео",
    "browser-unixfs-ui":"Открытие CAR и ограничение активного содержимого",
    "platform-windows":"Две вкладки, изолированное окно и повторный вход",
    "platform-transitions":"Переходы, Паника и возврат из браузера",
    "platform-server":"Правила входа, роли, категории и встречи",
    "platform-channel":"Каналы, черновик, ограничения и блокировка",
    "platform-devices":"Отказ в доступе, повтор и остановка устройств",
    "platform-appearance":"Оформление оболочки и каталог",
    "platform-widgets":"Палитра, вкладки и обратимое изменение полей",
    "platform-dialog":"Правка, ответы, реакции, пересылка и поиск",
    "platform-mail":"Ящики, фильтры, шаблоны, сброс и отмена",
    "dialog-panel":"Истории, стикеры, запись и прослушивание",
    "identity-password":"Смена пароля и вход в обе карточки",
    "identity-profile":"Создание, резервирование и отзыв устройства",
    "account-storage":"Конфликт записей и сохранность профиля",
    "device-sync-ui":"Привязка, синхронизация и повторный вход",
    "private-groups":"Группы, темы, опросы, задачи и отзыв",
    "communities":"Поиск, вступление и права участников",
    "upload-privacy":"Метаданные изображений и проверка типа файла",
    "air-camera":"Входящая картинка и выбор устройств",
    "air-tracks":"Воспроизведение тестовых видеодорожек",
    "native-voice-room":"Вход в Эфир, тишина, смена комнаты и Паника",
    "rtc-activity":"Одновременная речь, выключение звука и индикатор",
    "anonymous-video-policy":"Ограничения видео в анонимном профиле",
    "client-audit-ui":"Контакты, архив, навигация и блокировка",
    "appearance-accent":"Темы, акценты и контраст",
    "mail-appearance":"Вкладки настроек, тема и автосохранение письма",
    "callsign-reflections":"Блики и режим уменьшения движения",
    "callsign-studio":"Оформление позывного",
    "showcase-gallery-ui":"Шаблоны и сохранность исходного проекта",
    "builder-browsers":"Конструктор и экспорт в разных браузерах",
    "browser-local-ui":"Вкладки, закладки и изоляция Alt и IPFS",
    "browser-desk":"Управление вкладками и меню браузера",
    "download-ui":"Загрузки и мобильная вёрстка",
    "fast-profile":"Быстрый профиль",
    "progressive-site-ui":"Постепенное открытие сайта",
    "tor-copies-ui":"Копии публикаций через Tor",
    "video-hub":"Подписки, сохранение и поиск видео",
    "fold-invitation":"Приглашение, вступление и возврат в беседу",
    "profile-cards-ui":"Карточки профиля и политика содержимого",
    "reputation-live-session":"События репутации и активное соединение",
    "reputation-withdraw-ui":"Отзыв оценки после повторного входа",
    "reputation-share-ui":"Отметки, неизвестный автор и подмена",
    "reputation-ui":"Оценки, контакт и разделение профилей",
    "reputation-style-ui":"Поиск, правка и оформление репутации",
    "reputation-ipfs":"Оценки публикаций IPFS",
    "settings-appearance":"Внешний вид настроек",
    "security-coach-mobile":"Уведомления безопасности на узком экране",
    "ipfs-car-ui":"Обработка архива IPFS",
    "design-motifs":"Эмблемы и визуальные мотивы",
    "design-workspace":"Рабочее пространство",
    "reading-folds":"Навигация в переписке",
    "studio-ui":"Панели редактора",
}
outcomes = {}
inventories = {}
# A fresh run always supersedes the earlier one, even when it failed.
for historical, group in [(True, previous), (False, batches)]:
    for batch in group:
        path = (root/batch).resolve()
        inventory = None
        if historical:
            source = path.parent / "audit-final.json"
            if source not in inventories:
                inventories[source] = {"{file}:{line}:{column}".format(**x): x for x in load(source)["controls"]}
            inventory = inventories[source]
        for name, result in load(path/"runs.json").items():
            outcomes[name] = (result, path/name, inventory)
seen, acted = defaultdict(set), defaultdict(set)
events = defaultdict(set)
rows = []
widgets = []
fresh = set()
for name, (result, path, inventory) in sorted(outcomes.items()):
    historical = inventory is not None
    passed = result["state"] == "pass"
    keys = load(path/"events.json") if passed else {}
    # Standalone component and design fixtures can also be tagged by Vite.
    # Never include those sources in the production denominator or numerator.
    keys = {k:v for k,v in keys.items() if k.split(":")[0] in audit["files"]}
    for key, hits in keys.items():
        if historical and (key not in inventory or inventory[key] != signatures.get(key)):
            if set(hits) - {"shown"}:
                raise ValueError("Changed control, rerun "+name+" "+key)
            continue
        if key not in signatures:
            raise ValueError("Stale UI events, regenerate the inventory or retest "+name+" "+key)
        if "shown" in hits:
            seen[key].add(name)
        if set(hits)-{"shown"}:
            acted[key].add(name)
            if not historical and signatures[key]["tag"] == "button":
                fresh.add(key)
        events[key].update(hits)
    rows.append(["Предыдущий прогон" if historical else "Интерфейс", "Пройден" if passed else "Сбой", titles.get(name,name)+" · "+name, str(round(result["ms"]/1000,1))+" с",
                 str(sum(bool(set(h)-{"shown"}) for h in keys.values()))+" элементов с действием" if keys else "Без привязки к разметке"])
    if historical:
        continue
    if passed and name == "platform-sections":
        for case in load(path/"sections.json"):
            rows.append(["Экраны","Пройден",case["id"],f'{case["width"]} px · {case["profile"]}',
                         case["theme"]+" · "+case["accent"]])
    if passed and name == "platform-settings":
        for item in load(path/"matrix.json"):
            if "pairs" in item:
                detail = (f'{item["fields"]} параметров · {item["pairs"]} пар значений · '
                          f'{item["rows"]} наборов × {item["profiles"]} профиля')
            else:
                detail = f'{item["periods"]} расписаний по минутам недели · {item["limits"]} сочетаний лимитов'
            rows.append(["Настройки","Пройден",item["name"],item["engine"],detail])
    if passed and name == "platform-inspect":
        kinds = {"changed":"Изменение", "review":"Перепроверить", "blocked":"Недоступен"}
        for item in load(path/"inspect.json"):
            rows.append(["Обход",kinds[item["result"]],item["key"],str(item["width"])+" px",item["id"]])
    if passed and name == "platform-transitions":
        for profile, source, target in load(path/"transitions.json"):
            rows.append(["Переходы","Пройден",source+" → "+target,profile,name])
    if passed and name == "platform-widgets":
        widgets = load(path/"widgets.json")
        for w in widgets:
            if w["state"] != "pass" or len(w["tabs"]) != 3:
                raise ValueError("Incomplete widget case")
            rows.append(["Виджеты","Пройден",w["title"],str(w["width"])+" px",w["type"]+" · 3 вкладки"])
def area(file):
    """Primary functional area by source. Shared controls are counted once."""
    name = Path(file).stem
    if "SiteBuilder" in file:
        return "Конструктор"
    for label, prefixes in [
        ("Браузер", ("Browser",)),
        ("Почта", ("Mail", "ProfileMail")),
        ("Серверы и группы", ("Group","Server","Room","Community")),
        ("Чаты и истории", ("Dialog","Direct","ContactFiles","PersonalStickers","PackTransfer","Emoji","Sticker","Story","Motion","Message")),
        ("Путешествия и медиа", ("Explore","Travel","Discovery","Social","Movie","MediaShelf","VideoHub","Cinema")),
        ("Эфир и устройства", ("Air","ContactAir","ContactVoice","DesktopAir","Voice","Sound","LiveStudio")),
        ("Безопасность", ("Security","QuickAccess","Recovery")),
        ("Репутация", ("Reputation","PersonalRatings")),
        ("Сеть и хранилище", ("Net","TorCopies","Download","Attachment","FileCustody","Bridge","Entry","Entrance","LinkedDownload")),
        ("Профиль и синхронизация", ("Identity","Card","Profile","Device","TorDevice","Replica","Invitation","Pair")),
    ]:
        if name.startswith(prefixes):
            return label
    return "Оболочка и общие элементы"


controls = []
areas = defaultdict(Counter)
for key, c in sorted(signatures.items(),key=lambda x:(x[1]["file"],x[1]["line"],x[1]["column"])):
    status = "Действие" if acted[key] else "Виден" if seen[key] else "Без события"
    tests = ", ".join(sorted(acted[key] or seen[key]))
    if c["tag"] == "button":
        areas[area(c["file"])][status] += 1
    if c["tag"] == "button" and acted[key] == {"platform-inspect"}:
        rows.append(["Только обход","Уточнить эффект",c.get("label") or Path(c["file"]).stem,
                     area(c["file"]),key])
    if c["tag"] == "button" and not acted[key]:
        rows.append(["Без нажатия",status,c.get("label") or Path(c["file"]).stem,
                     area(c["file"]),key])
    title=c.get("label","")
    safe_title=("'"+title) if title.startswith(("=","+","-","@")) else title
    controls.append([key,c["tag"],status," ".join(sorted(events[key])),tests,safe_title])
    source=key.removeprefix("src/")
    rows.append(["Элементы",status,(title+" · " if title else "")+source,c["tag"],tests])
for label, counts in sorted(areas.items()):
    missing = counts["Виден"] + counts["Без события"]
    rows.append(["Разделы","Есть пробелы" if missing else "Все нажаты",label,
                 f'{counts["Действие"]} из {sum(counts.values())}',
                 f'Без нажатия {missing} · видны {counts["Виден"]} · без события {counts["Без события"]}'])
with (root/"controls.csv").open("w",encoding="utf-8-sig",newline="") as f:
    writer=csv.writer(f, delimiter=";")
    writer.writerow(["Исходник, строка и столбец","Элемент","Статус","События","Сценарии действия или показа","Подпись из исходника"])
    writer.writerows(controls)
if (root/"unit-final.json").exists():
    for suite in load("unit-final.json")["testResults"]:
        for test in suite["assertionResults"]:
            rows.append(["Логика",{"passed":"Пройден","failed":"Сбой"}.get(test["status"],"Пропуск"),
                         test["fullName"],"Vitest",Path(suite["name"]).name])
if (root/"desktop.jsonl").exists():
    for line in (root/"desktop.jsonl").read_text(encoding="utf-8-sig").splitlines():
        r=json.loads(line)
        if r.get("Test") and r["Action"] in ("pass","fail","skip"):
            rows.append(["Windows",{"pass":"Пройден","skip":"Пропуск","fail":"Сбой"}[r["Action"]],r["Test"],"Go",r["Package"].split("/")[-1]])
# Optional operator notes contain only manually reviewed, public-safe summaries.
notes = load("acceptance.json") if (root/"acceptance.json").exists() else {}
rows.extend(notes.get("rows",[]))
counts = {section:dict(Counter(r[1] for r in rows if r[0]==section)) for section in dict.fromkeys(x[0] for x in rows)}
buttons = [c for c in controls if c[1]=="button"]
totals = {"sections":counts,"freshButtons":len(fresh),"buttons":dict(Counter(c[2] for c in buttons)),
          "fieldsRestored":len({k for w in widgets for k in w.get("fields",[])}),
          "collections":sum(len(w.get("collections",[])) for w in widgets),
          "reordered":sum(w.get("reordered",0) for w in widgets),
          "elements":len(controls),"buttonTotal":len(buttons)}
totals["areas"] = dict(areas)
dump("summary.json", totals)
print(json.dumps(totals,ensure_ascii=False))
report = {"summary":totals,"rows":rows,"notes":notes.get("notes",[])}
page = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
(root/"index.html").write_text(page.replace("/*DATA*/",json.dumps(report,ensure_ascii=False).replace("<",r"\u003c")),encoding="utf-8")
