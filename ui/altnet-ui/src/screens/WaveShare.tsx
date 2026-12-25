import {useState} from "react";
import {ChevronDown,Copy,Import,Radio} from "lucide-react";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import type {NetworkView} from "../core/communities/catalogue";
import {album,makeCover,moods} from "../core/communities/album";
import AlbumArt from "./AlbumArt";
import {genres,readShare,shareWave,snapshot} from "../core/communities/waveList";
import type {Change,Playlist,Shelf} from "../core/sites/movieShelf";

type Props={profile:Profile;owner:ProfileView;view:NetworkView;list?:Playlist;data:Shelf;change:(action:Change)=>Promise<boolean>};
export default function WaveShare({profile,owner,view,list,data,change}:Props){
  const current=view.own,prior=current?.wave;
  const [alias,name]=useState(current?.alias??""),[genre,choose]=useState(prior?.genre??"");
  const [renew,extend]=useState(!!view.renewUntil),[busy,wait]=useState(false),[note,tell]=useState("");
  const [text,set]=useState(""),[preview,show]=useState<Playlist>();
  const [artError,artWarn]=useState("");
  const [ask,confirm]=useState(false);
  const own=!!list?.items.length&&list.items.every(t=>t.kind==="music");
  const canPublish=own&&list!.items.length<=12&&list!.items.every(t=>t.title.length<=60);
  async function publish(remove:boolean){
    if(busy)return;
    wait(true);tell("");
    try{
      const wave=remove?undefined:snapshot(list!,genre);
      const result=await accountService.discovery(profile,owner.id,{op:"wave",alias:alias.trim(),issued:current?.issued??0,wave,renew});
      confirm(false);
      tell((remove?"Подборка снята.":"Подборка подписана. ")+(result.view.links.length?"Обновление передадим при обмене.":"Настройте обмен в «Путешествиях» в разделе каталога."));
    }catch{tell("Изменения не опубликованы. Проверьте названия, доступ к профилю и размер подборки. Попробуйте сократить список.");}
    finally{wait(false);}
  }
  async function copy(){
    try{await navigator.clipboard.writeText(shareWave(list!));tell("Ссылка скопирована. Отправьте её в личном чате AltNet.");}
    catch{tell("Проверьте названия треков и разрешение на копирование.");}
  }
  return <>
    {own&&<section aria-label="Оформление альбома" className="aw-design">
      <AlbumArt cover={list!.cover} cid={list!.items[0].cid}/>
      <div>
        <strong dir="auto">{list!.name}</strong>
        <div className="aw-row aw-pick">
          <label className="vh-action aw-file">Выбрать обложку
            <input type="file" aria-label="Выбрать обложку" disabled={busy} accept="image/jpeg,image/webp,image/png" onChange={async e=>{
              const file=e.target.files?.[0];
              e.target.value="";
              if(!file)return;
              wait(true);tell("");artWarn("");
              try{
                const cover=await makeCover(file);
                if(!await change({op:"album",name:list!.name,cover,mood:list!.mood}))throw Error();
              }catch{artWarn("Не удалось сохранить обложку. Попробуйте PNG, JPEG или WebP до 10 МиБ.");}
              finally{wait(false);}
            }}/>
          </label>
          {list!.cover&&<button className="vh-action" disabled={busy} onClick={()=>change({op:"album",name:list!.name,mood:list!.mood})}>Сбросить обложку</button>}
          <label>Настроение<select disabled={busy} value={list!.mood??""} onChange={e=>change({op:"album",name:list!.name,cover:list!.cover,mood:e.target.value||undefined})}>
            <option value="">По жанру</option>{Object.entries(moods).map(([m,title])=><option key={m} value={m}>{title}</option>)}
          </select></label>
        </div>
        <small>Пиксельная обложка из центра фото. Оригинал остаётся у вас.</small>
      </div>
    </section>}
    {artError&&<p role="alert">{artError}</p>}
    <details className="aw-share">
    <summary><Radio size={16}/> AltWave · Поделиться или импортировать <ChevronDown size={16}/></summary>
    {prior&&<p>Сейчас опубликовано «{prior.name}» · {prior.tracks.length} тр. Удаление личной копии не снимает публикацию.</p>}
    {own&&list!.items.length<=40&&<>
      <button className="vh-action" onClick={()=>void copy()}><Copy size={15}/>Скопировать ссылку на подборку</button>
      <p>В ссылке обложка, настроение, названия и CID треков. Любой, кто получит её, сможет переслать дальше. Это снимок без автоматических обновлений.</p></>}
    {owner.primary&&(prior||canPublish)&&<>
      <strong>Открытый каталог · одна подборка на профиль</strong>
      <p>Псевдоним, жанр, обложка, настроение, название и CID с названиями треков станут доступны за пределами контактов на 3 дня. Получатели могут сохранить копии. Файлы отдельно закрепите в медиатеке.</p>
      {!!current?.items.length&&<p>Другие записи объявления ({current.items.length}) останутся под тем же псевдонимом. Срок всего объявления начнётся заново.</p>}
      {canPublish&&<>
        <label>Псевдоним<input aria-label="Псевдоним AltWave" autoComplete="off" maxLength={32} readOnly={!!current?.items.length} value={alias} onChange={e=>name(e.target.value)}/></label>
        <label>Жанр подборки<select value={genre} onChange={e=>choose(e.target.value)}><option value="">Разные жанры</option>
          {Object.entries(genres).map(([id,title])=><option key={id} value={id}>{title}</option>)}</select></label>
        <strong dir="auto">{list!.name}</strong>
        <ol>{list!.items.map(t=><li key={t.cid}><bdi>{t.title}</bdi> · <small>{t.cid}</small></li>)}</ol>
      </>}
      <label><input type="checkbox" checked={renew} onChange={e=>extend(e.target.checked)}/>Продлевать всё объявление до 30 дней при открытом профиле</label>
      <div className="aw-row">
        {canPublish&&<button className="vh-action vh-primary" disabled={busy||!alias.trim()} onClick={()=>void publish(false)}>{prior?"Заменить открытую подборку":"Опубликовать подборку"}</button>}
        {prior&&<button className="vh-action" disabled={busy} onClick={()=>ask?void publish(true):confirm(true)}>{ask?"Подтвердить снятие":"Снять подборку"}</button>}
        {ask&&<button className="vh-action" onClick={()=>confirm(false)}>Отмена</button>}
      </div>
    </>}
    {!canPublish&&<p>В открытый каталог можно добавить до 12 музыкальных записей с названиями до 60 символов. Ссылка вмещает до 40 треков.</p>}
    {!owner.primary&&<p>Публиковать можно на основном устройстве.</p>}
    <textarea rows={2} placeholder="altwave:1.…" maxLength={32768} spellCheck={false} aria-label="Ссылка AltWave" value={text}
      onChange={e=>{set(e.target.value);show(undefined);tell("");}}/>
    <button className="vh-action" disabled={!text.trim()} onClick={()=>{
      try{show(readShare(text.trim()));tell("Проверьте названия. Подлинность автора ссылки не подтверждена.");}
      catch{tell("Ссылка AltWave повреждена или содержит неподдерживаемые записи.");}
    }}><Import size={15}/>Проверить ссылку</button>
    {preview&&<>
      <div className="aw-info"><AlbumArt cid={preview.items[0].cid} cover={preview.cover}/>{preview.mood&&moods[preview.mood as keyof typeof moods]}</div>
      <label>Название копии<input maxLength={48} value={preview.name} onChange={e=>show({...preview,name:e.target.value})}/></label>
      <ol>{preview.items.map(t=><li key={t.cid}>{t.title} · <small>{t.cid}</small></li>)}</ol>
      {data.playlists?.some(l=>l.name.toLowerCase()===preview.name.trim().toLowerCase())?<p>Такое имя уже занято. Переименуйте копию.</p>:
        <button className="vh-action" disabled={busy||!preview.name.trim()} onClick={async()=>{
          wait(true);
          try{if(await change({op:"mix",name:preview.name.trim(),items:preview.items,...album(preview)})){set("");show(undefined);tell("Подборка добавлена. Файлы не скачивались.");}}
          finally{wait(false);}
        }}>Добавить копию в плейлисты</button>}
    </>}
    {note&&<p role="status">{note}</p>}
  </details></>;
}
