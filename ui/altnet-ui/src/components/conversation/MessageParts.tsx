import { useRef } from "react";
import { ArrowUpLeft, Copy, Download, File, Image as ImageIcon, Quote, Reply, X } from "lucide-react";
import MessageSiteText from "../MessageSiteText";
import { getBlob } from "../../core/content/blobStore";
import { shortCid } from "../../core/content/cid";
import { messageParagraphs } from "./quoteText";
import "./messageParts.css";

type FileInfo = { cid: string; name: string; mime: string; size: number };
const raster = new Set(["image/png", "image/jpeg", "image/webp", "image/gif"]);

export function ConversationText({ text, onOpenSite }: {
  text: string; onOpenSite?: (address: string, trigger: HTMLButtonElement) => void;
}) {
  if (typeof text !== "string" || !text) return null;
  return <div className="cv-text">{messageParagraphs(text).map(({ quote, lines }, i) => {
    const content = <MessageSiteText text={lines.join("\n")} onOpenSite={onOpenSite}/>;
    return quote ? <blockquote key={i} aria-label="Цитата"><Quote size={17} aria-hidden="true"/><span>{content}</span></blockquote> : <p key={i}>{content}</p>;
  })}</div>;
}

export function ReplyExcerpt({ author, text, onJump }: { author?: string; text: string; onJump?: () => void }) {
  const contents = <>
    <Reply size={16} aria-hidden="true"/>
    <span><b>{author ? "Ответ · " + author : "Ответ"}</b><span>{text}</span></span>
    {onJump && <ArrowUpLeft size={13} aria-hidden="true"/>}
  </>;
  if (onJump) {
    return <button type="button" className="cv-reply" onClick={onJump} title="Перейти к исходному сообщению">{contents}</button>;
  }
  return <div className="cv-reply">{contents}</div>;
}

const formats = new Map([
  ["application/pdf", "PDF"],
  ["application/zip", "ZIP"],
  ["text/plain", "Текст"],
  ["audio/mpeg", "MP3"],
  ["video/mp4", "MP4"],
]);

function fileSize(bytes: number) {
  if (!Number.isFinite(bytes) || bytes < 0) return "Размер неизвестен";
  const units = ["Б", "КБ", "МБ", "ГБ"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index++;
  }
  return value.toLocaleString("ru", { maximumFractionDigits: 1 }) + " " + units[index];
}

export function AttachmentCard({ attachment, onCopy, onRemove }: { attachment: FileInfo; onCopy?: () => void; onRemove?: () => void }) {
  const preview = useRef<HTMLDialogElement>(null);
  const blob = getBlob(attachment.cid);
  const mime = typeof attachment.mime === "string" ? attachment.mime.toLowerCase() : "";
  const image = raster.has(mime);
  const previewUrl = image && blob && raster.has(blob.mime.toLowerCase()) ? blob.url : undefined;
  const Icon = image ? ImageIcon : File;
  const format = image ? mime.slice(6).toUpperCase() : formats.get(mime) ?? "Файл";
  return <div className="cv-file" aria-label={"Вложение · " + attachment.name}>
    {previewUrl ? <button type="button" className="cv-file-thumb" aria-label={"Просмотреть изображение " + attachment.name} onClick={() => preview.current?.showModal()}>
      <img src={previewUrl} alt=""/>
    </button> : <span className="cv-file-icon" aria-hidden="true"><Icon size={20}/></span>}
    <span className="cv-file-info">
      <strong title={attachment.name}>{attachment.name}</strong>
      <small>{format} · {fileSize(attachment.size)}{!blob && " · Нет локальной копии"}</small>
    </span>
    <span className="cv-file-tools">
      {onCopy && <button type="button" title={"Скопировать CID · " + shortCid(attachment.cid)} aria-label={"Скопировать CID файла " + attachment.name} onClick={onCopy}><Copy size={15}/></button>}
      {blob && <a href={blob.url} download={attachment.name} title="Скачать" aria-label={"Скачать " + attachment.name}><Download size={16}/></a>}
      {onRemove && <button type="button" title="Убрать вложение" aria-label={"Убрать вложение " + attachment.name} onClick={onRemove}><X size={15}/></button>}
    </span>
    {previewUrl && <dialog ref={preview} className="cv-image-dialog" aria-label={attachment.name} onClick={event => {
      if (event.target === preview.current) preview.current?.close();
    }}>
      <header><strong>{attachment.name}</strong><button type="button" title="Закрыть изображение" aria-label="Закрыть изображение" autoFocus onClick={() => preview.current?.close()}><X size={20}/></button></header>
      <img src={previewUrl} alt={attachment.name}/>
    </dialog>}
  </div>;
}
