import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Feather, FilePenLine, Inbox, MessageCircle, Reply, Save, Stamp, X } from "lucide-react";
import "./mail.css";

type Variant = "signal" | "folio";
type Folder = "inbox" | "drafts";

interface Letter {
  id: string;
  initials: string;
  author: string;
  role: string;
  subject: string;
  date: string;
  day: string;
  paragraphs: string[];
}

const letters: Letter[] = [
  {
    id: "pass", initials: "ЛМ", author: "Лида Миронова", role: "Полевая редакция",
    subject: "Письмо с перевала", date: "25 ноября", day: "25",
    paragraphs: [
      "Привет! Мы вернулись с северного склона. На обратном пути нашли старую вышку: от неё видно сразу три долины, хотя на нашей карте подписаны только две.",
      "Для «Атласа эфира» я бы начала маршрут именно здесь. На рассвете на запад ложится узкая синяя тень. В этот момент хорошо видно тропу между камнями.",
      "Посмотришь в четверг новый разворот? Хочу сверить подпись к перевалу, пока помню местные названия.",
    ],
  },
  {
    id: "maps", initials: "ИВ", author: "Илья Волков", role: "Картограф",
    subject: "Подписи к новым картам", date: "24 ноября", day: "24",
    paragraphs: [
      "Я сверил названия речек с полевыми тетрадями. На северном листе ручей называется Медным, у посёлка — уже Малым. Обе подписи оставил в заметках.",
      "Когда будешь собирать разворот, поставь легенду внизу. Тогда возле поворота останется место для подписи Лиды.",
    ],
  },
  {
    id: "issue", initials: "ВШ", author: "Вера Штерн", role: "Мастерская печати",
    subject: "Бумага для первого выпуска", date: "22 ноября", day: "22",
    paragraphs: [
      "Для первого выпуска взяли тонкую тёплую бумагу. Проверили сгибы на пробном листе: карта раскрывается ровно и помещается в карман куртки.",
      "Если удобно, загляни в мастерскую к шести. Оставлю экземпляр с твоим именем на столе у окна.",
    ],
  },
  {
    id: "notes", initials: "МС", author: "Мирон Седов", role: "Архив маршрутов",
    subject: "Две минуты утреннего эфира", date: "20 ноября", day: "20",
    paragraphs: [
      "На утренней записи слышно, как лёд отходит от камней. После первой минуты поднимается ветер, и ручей будто исчезает.",
      "Давай оставим в подборке самое начало. Слушателю хватит двух минут, чтобы самому представить берег.",
    ],
  },
];

const mailPlaceKey = "altnet.designReview.mail.v1";
function readMailPlace(resume: boolean) {
  if (resume) {
    try {
      const saved = JSON.parse(localStorage.getItem(mailPlaceKey) || "null");
      const letter = letters.find(item => item.id === saved?.id);
      if (letter) return { id: letter.id, reader: saved.reader === true };
    } catch { /* Продолжаем с первого письма. */ }
  }
  return { id: letters[0].id, reader: false };
}

export default function DesignMail({ variant, onReturn, resume = false, visible = true }: { variant: Variant; onReturn: () => void; resume?: boolean; visible?: boolean }) {
  const [entry] = useState(() => readMailPlace(resume));
  const [folder, setFolder] = useState<Folder>("inbox");
  const [selected, setSelected] = useState(entry.id);
  const [mobileReader, setMobileReader] = useState(entry.reader);
  const [opened, setOpened] = useState<string[]>([entry.id]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const readerHeading = useRef<HTMLHeadingElement>(null);
  const focusRow = useRef<HTMLButtonElement>(null);
  const replyEditor = useRef<HTMLTextAreaElement>(null);
  const replyTrigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!visible) return;
    try { localStorage.setItem(mailPlaceKey, JSON.stringify({ id: selected, reader: mobileReader })); }
    catch { /* В памяти страницы почта доступна и при закрытом хранилище. */ }
  }, [selected, mobileReader, visible]);

  const rows = folder === "inbox" ? letters : letters.filter(letter => drafts[letter.id]?.trim() || editing === letter.id);
  const letter = rows.find(row => row.id === selected) ?? rows[0];
  const draftCount = letters.filter(row => drafts[row.id]?.trim()).length;
  const unread = letters.length - opened.length;
  const draft = letter ? drafts[letter.id] ?? "" : "";

  function read(row: Letter) {
    setSelected(row.id);
    setOpened(current => current.includes(row.id) ? current : [...current, row.id]);
    setEditing(null);
    setMobileReader(true);
    setNotice("");
    requestAnimationFrame(() => readerHeading.current?.focus({ preventScroll: true }));
  }

  function chooseFolder(next: Folder) {
    setFolder(next);
    setEditing(null);
    setMobileReader(false);
    setNotice("");
  }

  function backToList() {
    setMobileReader(false);
    setNotice("");
    requestAnimationFrame(() => focusRow.current?.focus({ preventScroll: true }));
  }

  function startReply(id: string) {
    setEditing(id);
    setNotice("");
    requestAnimationFrame(() => replyEditor.current?.focus());
  }

  function closeReply() {
    setEditing(null);
    requestAnimationFrame(() => (replyTrigger.current ?? focusRow.current)?.focus({ preventScroll: true }));
  }

  return <section aria-label="Почта AltNet" className="dm-mail" data-variant={variant} data-reading={mobileReader || undefined}>
    <div className="dm-mail-box">
      <header className="dm-mail-head">
        <div className="dm-mail-title"><Inbox size={22} aria-hidden="true"/><h1>Почта</h1></div>
        <button type="button" className="dm-mail-exit" onClick={onReturn} title="Вернуться к переписке" aria-label="Вернуться к переписке"><MessageCircle size={18}/></button>
      </header>
      <div className="dm-mail-folders" role="group" aria-label="Папки почты">
        <button type="button" onClick={() => chooseFolder("inbox")} aria-pressed={folder === "inbox"}>Входящие</button>
        <button type="button" onClick={() => chooseFolder("drafts")} aria-pressed={folder === "drafts"}>Черновики{draftCount > 0 && <b>{draftCount}</b>}</button>
      </div>
      <div className="dm-mail-list-title">{folder === "inbox" ? "Ноябрь" : "Ответы"}<span>{folder === "inbox" ? `Непрочитано · ${unread}` : `Черновиков · ${draftCount}`}</span></div>
      <div className="dm-mail-rows">
        {rows.map(row => <button type="button" key={row.id} ref={letter?.id === row.id ? focusRow : undefined}
          className="dm-mail-row" aria-current={letter?.id === row.id ? "true" : undefined} onClick={() => read(row)}>
          <span className="dm-mail-monogram" aria-hidden="true">{row.initials}</span>
          <span className="dm-mail-summary"><span className="dm-mail-author">{row.author}</span><strong>{row.subject}</strong><small>{folder === "drafts" ? drafts[row.id] : row.paragraphs[0]}</small></span>
          <span className="dm-mail-meta"><time>{row.date}</time>{!opened.includes(row.id) && <i role="img" aria-label="Непрочитано"/>}{drafts[row.id]?.trim() && <FilePenLine size={14} aria-label="Есть черновик"/>}</span>
        </button>)}
        {rows.length === 0 && <p className="dm-mail-empty"><FilePenLine size={20}/>Черновики ответов появятся здесь.</p>}
      </div>
    </div>
    <div className="dm-mail-reader">
      <div className="dm-mail-toolbar">
        <button className="dm-mail-mobile-back" type="button" onClick={backToList}><ArrowLeft size={17}/> К письмам</button>
        <span className="dm-mail-location"><Stamp size={17}/>{folder === "inbox" ? "Входящие" : "Черновики"}</span>
        {letter && <time>{letter.date}</time>}
      </div>
      {letter && <article className="dm-mail-letter" key={letter.id}>
        <div className="dm-mail-letterhead"><span>{letter.role}</span><span className="dm-mail-frank" aria-hidden="true"><i/><b>{letter.day}</b></span></div>
        <h2 ref={readerHeading} tabIndex={-1}>{letter.subject}</h2>
        <div className="dm-mail-byline"><span className="dm-mail-monogram">{letter.initials}</span><span><strong>{letter.author}</strong><small>Кому · мне</small></span></div>
        <div className="dm-mail-copy">{letter.paragraphs.map(line => <p key={line}>{line}</p>)}</div>
        <footer className="dm-mail-reply">
          {editing === letter.id ? <form onSubmit={event => {
            event.preventDefault();
            if (!draft.trim()) return;
            closeReply();
            setNotice("Черновик сохранён в этом сеансе.");
          }}>
            <div className="dm-mail-edit-head"><label htmlFor="dm-mail-answer"><Reply size={17}/>Мой ответ · {letter.author}</label>
              <button type="button" onClick={closeReply} title="Свернуть ответ" aria-label="Свернуть ответ"><X size={16}/></button></div>
            <textarea id="dm-mail-answer" ref={replyEditor} value={draft} rows={3} onChange={event => {
              const value = event.currentTarget.value;
              setDrafts(current => ({ ...current, [letter.id]: value }));
            }} placeholder="Ваш ответ"/>
            <button type="submit" className="dm-mail-primary" disabled={!draft.trim()}><Save size={16}/>Сохранить черновик</button>
          </form> : <button ref={replyTrigger} className="dm-mail-primary" type="button" onClick={() => startReply(letter.id)}>
            {draft.trim() ? <Feather size={16}/> : <Reply size={17}/>}
            {draft.trim() ? "Продолжить черновик" : "Ответить"}
          </button>}
          {notice && <p className="dm-mail-notice" role="status">{notice}</p>}
        </footer>
      </article>}
      {!letter && <div className="dm-mail-blank"><Feather size={28}/><h2>Ответы в работе</h2>
        <p>Выберите письмо во входящих, чтобы начать ответ.</p>
        <button className="dm-mail-primary" type="button" onClick={() => chooseFolder("inbox")}>Ко входящим</button></div>}
    </div>
  </section>;
}
