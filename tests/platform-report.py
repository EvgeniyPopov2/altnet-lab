"""Combine explicit batches from a single UI revision. Offline, no raw log excerpts."""
import csv
import json
from pathlib import Path
import sys
from collections import defaultdict, Counter

root = Path(sys.argv[1]).resolve()
batches = sys.argv[2:] or ["."]


def load(path):
    return json.loads((root/path).read_text(encoding="utf-8-sig"))


def dump(path, obj):
    (root/path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


audit = load("audit-final.json")
signatures = {"{file}:{line}:{column}".format(**x): x for x in audit["controls"]}
if len(signatures) != len(audit["controls"]):
    raise ValueError("Duplicate or incomplete source identifiers")
titles = {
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
for batch in batches:
    path = Path(batch)
    for name, result in load(path/"runs.json").items():
        outcomes[name] = (result, path/name)
seen, acted = defaultdict(set), defaultdict(set)
events = defaultdict(set)
rows = []
widgets = []
for name, (result, path) in sorted(outcomes.items()):
    passed = result["state"] == "pass"
    keys = load(path/"events.json") if passed else {}
    # Standalone component and design fixtures can also be tagged by Vite.
    # Never include those sources in the production denominator or numerator.
    keys = {k:v for k,v in keys.items() if k.split(":")[0] in audit["files"]}
    for key, hits in keys.items():
        if key not in signatures:
            raise ValueError("Stale UI events, regenerate the inventory or retest "+name+" "+key)
        if "shown" in hits:
            seen[key].add(name)
        if set(hits)-{"shown"}:
            acted[key].add(name)
        events[key].update(hits)
    rows.append(["Интерфейс", "Пройден" if passed else "Сбой", titles.get(name,name)+" · "+name, str(round(result["ms"]/1000,1))+" с",
                 str(sum(bool(set(h)-{"shown"}) for h in keys.values()))+" элементов с действием" if keys else "Без привязки к разметке"])
    if passed and name == "platform-transitions":
        for profile, source, target in load(path/"transitions.json"):
            rows.append(["Переходы","Пройден",source+" → "+target,profile,name])
    if passed and name == "platform-widgets":
        widgets = load(path/"widgets.json")
        for w in widgets:
            if w["state"] != "pass" or len(w["tabs"]) != 3:
                raise ValueError("Incomplete widget case")
            rows.append(["Виджеты","Пройден",w["title"],str(w["width"])+" px",w["type"]+" · 3 вкладки"])
controls = []
for key, c in sorted(signatures.items(),key=lambda x:(x[1]["file"],x[1]["line"],x[1]["column"])):
    status = "Действие" if acted[key] else "Виден" if seen[key] else "Без события"
    tests = ", ".join(sorted(acted[key] or seen[key]))
    title=c.get("label","")
    safe_title=("'"+title) if title.startswith(("=","+","-","@")) else title
    controls.append([key,c["tag"],status," ".join(sorted(events[key])),tests,safe_title])
    source=key.removeprefix("src/")
    rows.append(["Элементы",status,(title+" · " if title else "")+source,c["tag"],tests])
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
totals = {"sections":counts,"buttons":dict(Counter(c[2] for c in buttons)),
          "fieldsRestored":len({k for w in widgets for k in w.get("fields",[])}),
          "elements":len(controls),"buttonTotal":len(buttons)}
dump("summary.json", totals)
print(json.dumps(totals,ensure_ascii=False))
report = {"summary":totals,"rows":rows,"notes":notes.get("notes",[])}
page = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
(root/"index.html").write_text(page.replace("/*DATA*/",json.dumps(report,ensure_ascii=False).replace("<",r"\u003c")),encoding="utf-8")
