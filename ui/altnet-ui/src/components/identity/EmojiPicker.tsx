import license from "./emojibase-license.txt?raw";
import {Clock3,Star} from "lucide-react";
import {useState} from "react";
import {accountService,type Profile} from "../../core/identity/accountService";
import {categories,changeEmoji,findEmoji,initialEmoji,type EmojiPrefs} from "../../core/identity/emoji";
export default function EmojiPicker({profile,prefs=initialEmoji(),pick}:{profile:Profile;prefs?:EmojiPrefs;pick:(value:string)=>void}){
  const [query,search]=useState(""),[edit,editing]=useState(false),[group,select]=useState(prefs.recent.length?-2:0);
  const [error,hint]=useState(""),[limit,more]=useState(80);
  const rows=findEmoji(group,query,prefs);
  function set(event:Parameters<typeof changeEmoji>[1]){
    hint("");
    void accountService.deviceSpace(profile,s=>{s.emoji=changeEmoji(s.emoji??initialEmoji(),event);})
      .catch(()=>hint("Не удалось сохранить выбор. В избранном до 100 эмодзи."));
  }
  return <section className="dm-emoji">
    <div><input type="search" aria-label="Поиск эмодзи" placeholder="Например, ракета" value={query} onChange={e=>{search(e.target.value);more(80);}}/>
      <select aria-label="Тон кожи" value={prefs.tone} onChange={e=>set({tone:Number(e.target.value)})}>{["👋","👋🏻","👋🏼","👋🏽","👋🏾","👋🏿"].map((tone,i)=><option key={i} value={i}>{tone}</option>)}</select>
      <button type="button" aria-label="Отмечать любимые" aria-pressed={edit} onClick={()=>editing(!edit)}><Star size={16}/>{edit?"Готово":""}</button></div>
    <div className="emoji-tabs">{["Недавние","Любимые",...categories].map((cat,i)=>cat&&<button type="button" key={cat} aria-pressed={group===i-2&&!query} title={cat} onClick={()=>{select(i-2);search("");more(80);}}>
      {i===0?<Clock3 size={15}/>:i===1?<Star size={15}/>:cat}</button>)}</div>
    {edit&&<small>Выберите эмодзи, чтобы добавить в избранное или убрать из него.</small>}
    {group===10&&!query&&<small>Символы новых версий могут отображаться не на всех устройствах.</small>}
    <div className="emoji-grid" key={group+":"+query}>{rows.slice(0,limit).map(x=>{
      const value=x.tones[prefs.tone-1]??x.icon;
      return <button type="button" key={x.icon} aria-label={x.name} title={x.name} data-new={x.group===10} data-star={prefs.stars.includes(x.icon)}
        onClick={()=>{if(edit)set({star:x.icon});else{pick(value);set({recent:x.icon});}}}>{value}{x.group===10&&<small>{x.name}</small>}</button>;
    })}</div>
    {limit<rows.length&&<button type="button" onClick={()=>more(limit+80)}>Показать ещё · {rows.length-limit}</button>}
    {!rows.length&&<small>{query?"Нет совпадений":group===-1?"Нажмите звезду рядом с поиском и выберите эмодзи.":"Здесь появятся недавние эмодзи."}</small>}
    {!query&&group===-2&&!!rows.length&&<button type="button" onClick={()=>set({clear:true})}>Очистить недавние</button>}
    <details><summary>Данные Emojibase</summary><small>{license}</small></details>
    {error&&<small role="alert">{error}</small>}
  </section>;
}
