import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Check, Copy, Download } from "lucide-react";
import { maxIdentityText } from "./contactAddress";

export type Values = Record<string, string>;
export type Operation = (values: Values) => Promise<void>;
export function IdentityForm({ children, action, label, run, disabled=false }: {
  children?:ReactNode; action:string; label:string; run:Operation; disabled?:boolean;
}) {
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const pending = useRef(false);
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || disabled) return;
    const values = Object.fromEntries(new FormData(event.currentTarget)) as Values;
    if (values.confirmPassword !== undefined && values.password !== values.confirmPassword) {
      setError("Пароли должны совпадать."); return;
    }
    pending.current = true; setBusy(true); setError("");
    try { await run(values); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Действие не завершено. Попробуйте ещё раз."); }
    finally { pending.current = false; setBusy(false); }
  }
  return <form className="id-form" onSubmit={submit} aria-busy={busy}>
    {children}
    {error && <p className="id-error" role="alert">{error}</p>}
    <button type="submit" className="id-primary" data-identity-action={action} disabled={busy || disabled}>{busy ? "Подождите…" : label}</button>
  </form>;
}
export function Field({ name, label, value, password, secret, confirm, hint, maxLength, placeholder }: {
  name:string; label:string; value?:string; password?:"new"|"current"; secret?:boolean; confirm?:boolean; hint?:string; maxLength?:number; placeholder?:string;
}) {
  const id = useId();
  return <label className="id-field"><span>{label}</span>
    <input name={name} data-identity-field={name} type={password || secret ? "password" : "text"} autoComplete={password ? password + "-password" : "off"}
      defaultValue={value} minLength={password === "new" && !confirm ? 12 : undefined} maxLength={maxLength ?? (password ? 256 : 160)}
      required placeholder={placeholder} aria-describedby={hint ? id : undefined} spellCheck={false}/>
    {hint && <small id={id}>{hint}</small>}</label>;
}
export function PasswordPair() {
  return <div className="id-columns"><Field name="password" label="Пароль для входа" password="new" hint="От 12 символов."/>
    <Field name="confirmPassword" label="Повторите пароль" password="new" confirm/></div>;
}
export function ImportText({ name, label, value, onChange, hint, accept }: {
  name:string; label:string; value:string; onChange:(value:string)=>void; hint?:string; accept?:string;
}) {
  const [error,setError] = useState("");
  return <div className="id-import"><label className="id-field"><span>{label}</span>
    <textarea data-identity-field={name} name={name} rows={3} value={value} onChange={event => onChange(event.target.value)} required
      spellCheck={false} autoCapitalize="none" maxLength={maxIdentityText} aria-label={label}/>{hint && <small>{hint}</small>}</label>
    <label className="id-file">Загрузить из файла<input type="file" aria-label={"Загрузить " + label.toLowerCase()} accept={accept ?? ".txt,.json,.altnet,text/plain,application/json"}
      onChange={async event => {
        const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; if (!file) return;
        setError("");
        if (file.size > maxIdentityText) { setError("Выберите файл размером до 6 МиБ."); return; }
        try { onChange((await file.text()).trim()); } catch { setError("Не удалось прочитать файл."); }
      }}/></label>{error && <p role="alert" className="id-error">{error}</p>}</div>;
}
export function Material({ name, label, value, filename, secret }: {name:string; label:string; value:string; filename?:string; secret?:boolean}) {
  const field = useRef<HTMLTextAreaElement>(null);
  const [copied,setCopied] = useState(false);
  const [selected,setSelected] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); setSelected(false); }
    catch { field.current?.focus(); field.current?.select(); setSelected(true); }
  }
  function save() {
    const url = URL.createObjectURL(new Blob([value], {type:"text/plain;charset=utf-8"}));
    const a = document.createElement("a"); a.href=url; a.download=filename || "altnet.txt"; a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <div className={"id-material" + (secret ? " id-secret" : "")}><label className="id-field"><span>{label}</span>
    <textarea readOnly ref={field} rows={2} data-identity-value={name} value={value} spellCheck={false}/></label>
    <div className="id-actions"><button type="button" onClick={copy}>{copied ? <Check size={15}/> : <Copy size={15}/>}
      {copied ? "Скопировано" : "Копировать"}</button>
      {filename && <button type="button" onClick={save}><Download size={15}/>Сохранить файл</button>}</div>
    {selected && <p role="status" className="id-note">Текст выделен. Используйте команду копирования устройства.</p>}</div>;
}
