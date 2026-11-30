import type { RefObject } from "react";
import { X } from "lucide-react";
import type { Appearance } from "../core/settings/appearance";
import { RoomMark } from "../design/MotifArt";

export default function AppearanceDialog({ dialog, value, select }: {
  dialog: RefObject<HTMLDialogElement | null>; value: Appearance; select: (choice: Appearance) => void;
}) {
  return <dialog ref={dialog} className="an-appearance" aria-labelledby="an-theme-title" onClick={event => {
    if (event.target !== event.currentTarget) return;
    const r = event.currentTarget.getBoundingClientRect();
    if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) event.currentTarget.close();
  }}>
    <header><h2 id="an-theme-title">Оформление</h2><button type="button" aria-label="Закрыть оформление" onClick={() => dialog.current?.close()}><X size={18}/></button></header>
    <fieldset><legend className="sr-only">Тема интерфейса</legend>
      {(["pulse", "folio"] as const).map(style => <label className="an-swatch" data-swatch={style} key={style}>
        <span className="an-theme-preview" aria-hidden="true"><RoomMark motif="callsign" roomId={style === "pulse" ? "air" : "studio-notes"}/><i/><i/></span>
        <span className="an-swatch-name">{style === "pulse" ? "Пульс" : "Фолио"}<input type="radio" name="appearance" aria-label={style === "pulse" ? "Пульс" : "Фолио"} checked={value === style} onChange={() => select(style)}/></span>
        <small>{style === "pulse" ? "Тёмная тема" : "Светлая тема"}</small>
      </label>)}
    </fieldset>
    <button className="an-primary" type="button" onClick={() => dialog.current?.close()}>Готово</button>
  </dialog>;
}
