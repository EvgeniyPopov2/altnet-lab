import {useEffect,useState} from "react";
import {Fingerprint,LockKeyhole} from "lucide-react";
import {accountService as account} from "../../core/identity/accountService";
import {bioSupport} from "../../core/identity/quickLock";

function Pin({repeat=false}:{repeat?:boolean}){
  return <label className="id-field">{repeat?"Повторите PIN":"PIN · 6–12 цифр"}
    <input required name={repeat?"repeat":"pin"} type="password" autoComplete="off" inputMode="numeric"
      pattern="[0-9]{6,12}" minLength={6} maxLength={12}/></label>;
}
export default function QuickAccess({setup=false,closed}:{setup?:boolean;closed?:()=>void}){
  const [status,update]=useState(()=>account.quickStatus?.());
  const [busy,wait]=useState(false),[note,set]=useState("");
  useEffect(()=>{
    if(!status?.until)return;
    const timer=setTimeout(()=>update(account.quickStatus()),Math.max(1,status.until-Date.now()+10));
    return ()=>clearTimeout(timer);
  },[status]);
  if(!status)return null;
  const bio=bioSupport(),configured=status.bio||status.pin;
  if(!setup&&!configured)return null;
  function submit(e:React.FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(busy)return;
    const form=e.currentTarget,fields=new FormData(form);
    const pin=String(fields.get("pin")??""),password=String(fields.get("password")??"");
    const method=(e.nativeEvent as SubmitEvent).submitter?.getAttribute("value")==="bio"?"bio":"pin";
    form.reset();set("");
    if(setup&&method==="pin"&&pin!==fields.get("repeat")){set("PIN не совпадает.");return;}
    wait(true);
    const action=setup?account.configureQuick(password,method==="bio"?undefined:pin):account.unlock(pin,method);
    void action.then(()=>set("Готово. Для короткого перерыва нажмите «Закрыть экран»."),err=>{
      set(setup?(method==="bio"?"Проверьте пароль и доступность системной биометрии. Вход не настроен.":"Проверьте пароль и PIN."):
        err instanceof Error?err.message:"Нужен пароль.");
    }).finally(()=>{wait(false);update(account.quickStatus());});
  }
  const name=bio==="linux"?"Отпечаток пальца":"Системный вход";
  return <section className={setup?"id-panel id-quick":"id-quick"} data-quick-access="">
    {setup&&<><h3>Быстрый вход</h3>
      <p>Закройте экран на 15 минут. После пяти ошибок, полной блокировки или перезапуска понадобится пароль. Настройка действует до восьми часов только здесь.</p>
      {configured&&<div className="id-actions">
        <button type="button" className="id-primary" disabled={busy} data-screen-lock="" onClick={()=>{
          try{account.lockScreen();closed?.();}catch{update(account.quickStatus());set("Время истекло. Настройте вход заново.");}
        }}><LockKeyhole size={15}/>Закрыть экран</button>
        <button type="button" disabled={busy} onClick={()=>{account.disableQuick();update(account.quickStatus());set("");}}>Отключить</button>
      </div>}</>}
    <details open={!setup||!configured}>
      <summary>{setup?(configured?"Изменить способы входа":"Настроить на этом устройстве"):"Быстрый вход"}</summary>
      {(setup||status.pin)&&<form onSubmit={submit} data-quick-method="pin" autoComplete="off">
        {setup&&<label className="id-field">Пароль устройства AltNet<input type="password" required name="password" autoComplete="current-password"/></label>}
        <Pin/>{setup&&<Pin repeat/>}
        <button disabled={busy} type="submit" value="pin">{setup?(status.pin?"Сменить PIN":"Включить PIN"):"Открыть по PIN"}</button>
      </form>}
      {bio&&(setup||status.bio)&&<form onSubmit={submit} data-quick-method="bio">
        <small>{bio==="linux"?"Приложите палец к датчику после нажатия. Нужен отпечаток, зарегистрированный в Ubuntu.":"Способ проверки выберет система. Возможен системный PIN. Нужна поддержка WebAuthn PRF."}</small>
        {setup&&<label className="id-field">Пароль устройства AltNet<input type="password" required name="password" autoComplete="current-password"/></label>}
        <button disabled={busy} type="submit" value="bio"><Fingerprint size={16}/>{name}{setup&&status.bio?" · настроено":""}</button>
      </form>}
    </details>
    {(note||busy)&&<p role="status">{busy?"Подтвердите вход…":note}</p>}
  </section>;
}
