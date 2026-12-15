import { useContext, useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { ArrowDownLeft, Check, PencilLine, RotateCcw, X } from "lucide-react";
import type { BrandMotif } from "./brandMotifs";
import { CallSignContext, defaultCallSigns, sameCallSign, signPalettes, signShapes, type CallSign, type SignRoom } from "./callSigns";
import { RoomMark } from "./MotifArt";
import "./callSignEditor.css";

type EditorProps = { room: SignRoom; title: string; motif: BrandMotif };
const shapes = Object.entries(signShapes) as [CallSign["glyph"], typeof signShapes[CallSign["glyph"]]][];
const palettes = Object.entries(signPalettes) as [CallSign["palette"], typeof signPalettes[CallSign["palette"]]][];

export default function CallSignEditor(props: EditorProps) {
  const { overrides, apply } = useContext(CallSignContext);
  const [host, setHost] = useState<Element | null>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  if (!apply) return null;
  return <>
    <button ref={trigger} type="button" className="cs-trigger" title="Изменить позывной" aria-label="Изменить позывной"
      aria-haspopup="dialog" onClick={event => setHost(event.currentTarget.closest(".dw"))}><PencilLine size={15} aria-hidden="true"/></button>
    {host && createPortal(<EditorDialog {...props} saved={overrides[props.room] ?? defaultCallSigns[props.room]}
      onApply={sign => apply(props.room, sign)} onDismiss={() => { setHost(null); trigger.current?.focus({ preventScroll: true }); }}/>, host)}
  </>;
}

function EditorDialog({ room, title, motif, saved, onApply, onDismiss }: EditorProps & {
  saved: CallSign; onApply: (sign: CallSign) => void; onDismiss: () => void;
}) {
  const [draft, setDraft] = useState(saved);
  const modal = useRef<HTMLDialogElement>(null);
  const id = useId();
  useLayoutEffect(() => { if (modal.current && !modal.current.open) modal.current.showModal(); }, []);
  const colors = signPalettes[draft.palette];
  const paint = { "--cs-paper": colors.paper, "--cs-ink": colors.ink, "--cs-tint": colors.tint } as CSSProperties;
  return <dialog ref={modal} className="cs-dialog" aria-labelledby={id + "-title"} aria-describedby={id + "-about"}
    onClose={onDismiss} onClick={event => {
      if (event.target !== event.currentTarget) return;
      const b = event.currentTarget.getBoundingClientRect();
      if (event.clientX < b.left || event.clientX > b.right || event.clientY < b.top || event.clientY > b.bottom) event.currentTarget.close();
    }}>
    <form onSubmit={event => { event.preventDefault(); onApply(draft); modal.current?.close(); }}>
      <header className="cs-heading">
        <div><h2 id={id + "-title"}>Позывной беседы</h2><p id={id + "-about"}>{title} · Только у вас</p></div>
        <button type="button" className="cs-close" autoFocus aria-label="Закрыть мастерскую" onClick={() => modal.current?.close()}><X size={18}/></button>
      </header>
      <div className="cs-proof" style={paint} aria-hidden="true">
        <div className="cs-proof-large"><RoomMark motif={motif} roomId={room} preview={draft}/></div>
        <div className="cs-proof-small">
          <div className="cs-proof-sample"><small>В списке</small><strong><RoomMark motif={motif} roomId={room} preview={draft}/><span>{title}</span></strong></div>
          <div className="cs-proof-sample"><small>Во вкладке</small><strong><RoomMark motif={motif} roomId={room} preview={draft}/><span>{title}</span><ArrowDownLeft size={12}/></strong></div>
        </div>
      </div>
      <fieldset className="cs-field"><legend>Рисунок</legend><span className="cs-selection" aria-hidden="true">{signShapes[draft.glyph].label}</span>
        <div className="cs-options">{shapes.map(([key, option]) => <label className="cs-choice" key={key} title={option.label}>
          <input type="radio" name={id + "-glyph"} aria-label={option.label} checked={draft.glyph === key} onChange={() => setDraft(value => ({ ...value, glyph: key }))}/>
          <svg aria-hidden="true" viewBox="0 0 64 64" className="cs-glyph"><path d={option.path} fill="currentColor"/></svg>
        </label>)}</div>
      </fieldset>
      <fieldset className="cs-field"><legend>Палитра</legend><span className="cs-selection" aria-hidden="true">{colors.label}</span>
        <div className="cs-options">{palettes.map(([key, option]) => <label className="cs-choice" key={key} title={option.label}>
          <input type="radio" name={id + "-palette"} aria-label={option.label} checked={draft.palette === key} onChange={() => setDraft(value => ({ ...value, palette: key }))}/>
          <span className="cs-swatch" aria-hidden="true" style={{ background: `linear-gradient(126deg,${option.paper} 0 57%,${option.tint} 58% 74%,${option.ink} 75%)` }}/>
        </label>)}</div>
      </fieldset>
      <footer className="cs-actions">
        <button type="button" className="cs-reset" title="Вернуть исходный" aria-label="Вернуть исходный" disabled={sameCallSign(draft, defaultCallSigns[room])}
          onClick={() => setDraft(defaultCallSigns[room])}><RotateCcw size={16} aria-hidden="true"/><span>Сбросить</span></button>
        <button type="button" className="cs-cancel" onClick={() => modal.current?.close()}>Отмена</button>
        <button type="submit" className="cs-apply"><Check size={16} aria-hidden="true"/>Применить</button>
      </footer>
    </form>
  </dialog>;
}
