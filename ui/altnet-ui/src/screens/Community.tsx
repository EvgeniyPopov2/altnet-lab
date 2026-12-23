import {useState,type FormEvent} from "react";
import {ArrowRight,BookOpen,Check,ChevronDown,Clapperboard,Compass,Globe2,LogOut,Settings2,UserRound,X} from "lucide-react";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import {defaultSign,showcase,type Selection} from "../core/identity/profileShowcase";
import {getPrivacyProfile} from "../core/settings/profile";
import {announcement,newTag,readAnnouncement,topics,type Topic,type Community} from "../core/communities/directory";
import type {Communities} from "../core/communities/useCommunities";
import {ProfileMark,type OpenSite} from "../components/identity/ProfileCard";
import ReputationControl from "../components/identity/ReputationControl";
import {signPalettes} from "../design/callSigns";
import {DeviceChannels} from "../components/identity/DeviceCopies";
import {Art} from "./ServerStudio";
import {receivedBoard} from "../core/communities/useChannels";
import {hosted} from "../core/communities/rooms";
import RoomChannels from "./RoomChannels";
import {roles,type Packet} from "../core/communities/rooms";
import "./community.css";

// Никаких внешних обложек. Палитра и рисунок берутся из карточки создателя.
function Horizon({row,hub}:{row:Community;hub:Communities}){
  const state=hub.channels.state;
  const packet=state&&receivedBoard(state,row)?.packet;
  const look=row.mine?state&&hosted(state,row.tag).server?.look:packet?.kind==="board"?packet.portal?.look:undefined;
  if(look)return <div className="cm-horizon" aria-hidden="true"><Art look={look}/><ProfileMark person={row.person}/></div>;
  const tone=signPalettes[(row.person.showcase??defaultSign(row.person.id)).palette];
  const variant=Object.keys(topics).indexOf(row.topic)%3;
  return <div className="cm-horizon" style={{background:tone.ink,color:tone.paper}} aria-hidden="true">
    <svg viewBox="0 0 360 96" preserveAspectRatio="xMidYMid slice">
      <g fill="currentColor">
        <circle cx={268-variant*72} cy="48" r="29" opacity=".91"/>
        <path opacity=".13" d="M0 64L54 28 99 53 130 40 170 70 238 26 301 62 360 20V96H0Z"/>
        <path fill={tone.tint} d={["M0 70L90 32 156 78 196 58 230 75 295 40 360 63V96H0Z","M0 68L46 42 109 70 143 37 220 70 277 19 339 54 360 42V96H0Z","M0 67L71 32 146 63 217 40 293 68 360 30V96H0Z"][variant]}/>
        <path fill={tone.ink} d="M0 49L79 74 144 54 243 83 318 58 360 68V96H0Z"/>
        <path opacity=".25" d="M0 74L72 61 155 94 204 75 267 90 360 59V96H0Z"/>
        <path className="cm-trail" fill="none" stroke="currentColor" strokeDasharray="3 5" d="M-8 71Q43 -6 106 29T217 38T370 15"/>
        <path d="M102 24l5 5-5 5-5-5zM220 32l5 5-5 5-5-5zM32 13h2v2h-2zM184 9h2v2h-2zM328 38h3v3h-3z"/>
      </g>
    </svg>
    <ProfileMark person={row.person}/>
  </div>;
}

function Notice({row}:{row:Community}){
  return <>{row.caution?<strong className="cm-caution">Ваша отметка «Осторожно»</strong>:row.trusted?<span className="cm-trust">Вы отметили доверие</span>:null}</>;
}
function Proof({row}:{row:Community}){
  return <div className="cm-proof">
    <span>Владелец · {row.person.displayName} · {row.person.callsign}</span>
    <code dir="ltr">{row.person.id}</code>
    {row.person.showcase?.bio&&<p>О владельце · {row.person.showcase.bio}</p>}
    <span>{row.movie?"Видео":"Сайт"} · #{row.tag}</span>
    <code dir="ltr">{row.cid}</code>
  </div>;
}

type Access={hub:Communities;open:(id:string)=>void};
export function CommunityCard({row,hub,open,invitation}:Access&{row:Community;invitation?:Packet}){
  const [busy,wait]=useState(false),[error,fail]=useState(false);
  async function join(){
    wait(true);fail(false);
    try{await hub.change({id:row.id,join:true});open(row.id);}
    catch{fail(true);}
    finally{wait(false);}
  }
  return <article className="cm-tile" data-community={row.cid}>
    <Horizon row={row} hub={hub}/>
    <div className="cm-copy">
      <small>{topics[row.topic]} · {row.movie?"Видео":"Сайт"}</small>
      <h2 dir="auto">{row.name}</h2>
      <p>{row.person.callsign} · {row.person.id.slice(0,10)}</p>
      <Notice row={row}/>
      {invitation?.kind==="board"&&invitation.role!=="removed"&&<strong className="cm-trust" data-room-invite>
        {row.joined?"Каналы":"Приглашение"} · {roles[invitation.role]} · {invitation.channels.length}
      </strong>}
      <details>
        <summary>Предпросмотр <ChevronDown size={14}/></summary>
        <Proof row={row}/>
        {!row.joined&&<><p>Сервер будет виден только вам на этом устройстве. Владелец не получит уведомление.</p>
          <button type="button" className="cm-btn cm-primary" data-community-join disabled={!hub.ready||busy} onClick={()=>void join()}>Вступить <ArrowRight size={16}/></button></>}
        {error&&<p role="alert">Не удалось сохранить сервер. Проверьте карточку и свободное место.</p>}
      </details>
      {row.joined&&<button type="button" className="an-text-action" data-community-open onClick={()=>open(row.id)}>{row.mine?"Мой сервер":"Открыть сервер"} <ArrowRight size={16}/></button>}
    </div>
  </article>;
}

type EditorProps={profile:Profile;owner:ProfileView;edit?:Community;cancel:()=>void;done:(id?:string)=>void};
export function CommunityEditor({owner,profile,edit,cancel,done}:EditorProps){
  const style=owner.showcase??{...defaultSign(owner.id),bio:"",items:[]};
  const choices=style.items.filter(item=>!readAnnouncement(item));
  const [tag]=useState(()=>edit?.tag??newTag());
  const [topic,choose]=useState<Topic>(edit?.topic??"t");
  const [name,rename]=useState(edit?.name??"");
  const [cid,select]=useState(edit?.cid??"");
  const [manual,type]=useState("");
  const [movie,film]=useState(edit?.movie??false);
  const [busy,wait]=useState(false),[closing,close]=useState(false);
  const [error,fail]=useState("");
  const source=style.items.find(item=>item.cid===cid);
  function pick(item?:Selection){
    select(item?.cid??"");film(!!item?.title.startsWith("▶ "));
    rename(item?.title.replace(/^(?:▶ )?(?:#[a-z0-9-]{1,16} )?/,"").slice(0,35).replace(/[\uD800-\uDBFF]$/,"").trim()??"");
  }
  async function submit(event:FormEvent){
    event.preventDefault();
    if(busy)return;
    const latest=accountService.getSnapshot().profiles?.[profile];
    if(!owner.primary||latest?.id!==owner.id||latest.revision!==owner.revision||getPrivacyProfile()!==profile){
      fail("Профиль изменился. Откройте раздел заново.");return;
    }
    const root=cid||manual.trim().replace(/^ipfs:\/\//,"").replace(/\/$/,"");
    if(!source&&style.items.some(item=>item.cid===root)){
      fail("Этот материал уже есть в карточке. Выберите его из списка.");return;
    }
    wait(true);fail("");
    try{
      const item=closing&&edit?{cid:edit.cid,title:(edit.movie?"▶ ":"")+edit.name}:
        announcement({name:name.trim(),movie,topic,tag,cid:root});
      const items=source?style.items.map(row=>row===source?item:row):[...style.items,item];
      const next=showcase({...style,items});
      await accountService.rename(profile,{name:owner.displayName,callsign:owner.callsign,showcase:next});
      const updated=accountService.getSnapshot().profiles?.[profile];
      if(updated?.id!==owner.id||getPrivacyProfile()!==profile||!updated.showcase?.items.some(i=>i.cid===item.cid&&i.title===item.title))
        throw Error("Карточка не обновлена.");
      done(closing?undefined:owner.id+":"+tag);
    }catch(e){fail(e instanceof Error?e.message:"Не удалось обновить карточку.");}
    finally{wait(false);}
  }
  return <form className="cm-form" onSubmit={e=>void submit(e)}>
    <header><h2>{closing?"Снять объявление?":edit?"Настройки сообщества":"Создать сообщество"}</h2>
      <button type="button" aria-label="Закрыть настройки сообщества" disabled={busy} onClick={cancel}><X size={18}/></button></header>
    {closing?<p>После обновления карточки сервер исчезнет у получателей. Сам материал останется в подборке без метки. Прежние копии карточки могут сохраниться.</p>:<>
      {!edit&&<><p>Выберите основу сервера. Подойдут опубликованный сайт AltNet или видео.</p>
        {!!choices.length&&<label>В подборке<select data-community-source value={cid} onChange={e=>pick(choices.find(item=>item.cid===e.target.value))}>
          <option value="">Другой материал по CID</option>{choices.map(item=><option key={item.cid} value={item.cid}>{item.title}</option>)}
        </select></label>}
        {!cid&&<><label>Ссылка на публикацию<input required maxLength={100} data-community-cid placeholder="ipfs://bafy…" value={manual} onChange={e=>type(e.target.value)}/></label>
          <label>Формат<select value={movie?"movie":"site"} onChange={e=>film(e.target.value==="movie")}><option value="site">Сайт</option><option value="movie">Видео</option></select></label></>}
      </>}
      <label>Название сообщества<input required maxLength={35} placeholder="Например, Северный свет" data-community-name value={name} onChange={e=>rename(e.target.value)}/></label>
      <label>Категория<select value={topic} data-community-topic onChange={e=>choose(e.target.value as Topic)}>
        {Object.entries(topics).map(([id,t])=><option key={id} value={id}>{t}</option>)}
      </select></label>
      <p>{source?"Название и метка материала в подборке изменятся. ":"Материал займёт одно из трёх мест в подборке. "}
      Получатели полной карточки увидят объявление, ваш знак, описание и подборку. У них могут остаться копии.</p>
      <code>{movie?"▶ ":""}#{tag} ◈1{topic} {name.trim()}</code>
    </>}
    {error&&<p role="alert">{error}</p>}
    <footer><button type="submit" className="cm-btn cm-primary" data-community-publish disabled={busy||(!closing&&!source&&style.items.length>=3)}>{closing?"Подтвердить снятие":edit?"Сохранить":"Объявить в карточке"}</button>
      {edit&&<button className="cm-btn" type="button" data-community-withdraw disabled={busy} onClick={()=>close(!closing)}>{closing?"Назад":"Снять объявление"}</button>}
    </footer>
    {!source&&style.items.length>=3&&<p>Подборка заполнена. Выберите материал из списка или освободите место в профиле.</p>}
  </form>;
}

export function CommunityRoom({row,hub,explore,video,contact,site,watch,visit}:{
  visit?:{channel:number;agenda:boolean};
  watch?:(r:import("../core/communities/cinema").WatchRequest)=>void;
  row:Community;hub:Communities;explore:()=>void;video:()=>void;contact:()=>void;site:OpenSite;
}){
  const [editing,edit]=useState(false),[leaving,leave]=useState(false);
  const [busy,wait]=useState(false),[error,fail]=useState(false);
  async function exit(){
    wait(true);
    try{await hub.change({id:row.id,join:false});explore();}
    catch{fail(true);}
    finally{wait(false);}
  }
  if(!hub.owner)return null;
  return <section className="an-explore cm-room" data-community-room={row.cid}>
    <button className="an-text-action" onClick={explore}><Compass size={17}/> Путешествия</button>
    <article className="cm-tile">
      <Horizon row={row} hub={hub}/>
      <div className="cm-copy">
        <small>{topics[row.topic]} · {row.mine?"Владелец":"В моих серверах"}</small>
        <h1 dir="auto">{row.name}</h1>
        <p>{row.person.callsign} · #{row.tag}</p>
        <Notice row={row}/>
        <div className="cm-actions">
          {!row.movie&&<button className="cm-btn cm-primary" data-community-site onClick={e=>site("ipfs://"+row.cid,e.currentTarget)}><Globe2 size={16}/> Открыть сайт</button>}
          <button className={"cm-btn"+(row.movie?" cm-primary":"")} data-server-video onClick={video}><Clapperboard size={16}/>Видео и музыка</button>
          {!row.mine&&<button className="cm-btn" onClick={contact}><UserRound size={16}/> Карточка владельца</button>}
          {row.mine&&hub.owner.primary&&<button className="cm-btn" data-community-edit onClick={()=>edit(!editing)}><Settings2 size={16}/>Настроить</button>}
        </div>
      </div>
    </article>
    {editing&&row.mine&&hub.owner.primary&&<CommunityEditor key={hub.owner.revision} profile={hub.profile} owner={hub.owner} edit={row}
      cancel={()=>edit(false)} done={id=>{edit(false);if(!id)explore();}}/>}
    <DeviceChannels profile={hub.profile} owner={hub.owner} root={row.person.id} tag={row.tag}/>
    <RoomChannels visit={visit} watch={watch} key={hub.scope+row.id} hub={hub} row={row} owner={hub.owner}/>
    <article className="an-card">
      <header><BookOpen size={18}/><h2>Публикация владельца</h2></header>
      <Proof row={row}/>
      <p>Подпись подтверждает выбор владельца. Видео с такой же меткой могут предлагать и другие контакты.</p>
      {!row.mine&&<ReputationControl profile={hub.profile} kind="content" id={row.cid} label={row.name}/>}
    </article>
    {!row.mine&&(leaving?<div className="cm-actions">
      <p>Убрать сервер на этом устройстве? Контакт и оценки сохранятся.</p>
      <button className="cm-btn" data-community-confirm disabled={busy} onClick={()=>void exit()}><Check size={16}/>Да, выйти</button>
      <button className="cm-btn" disabled={busy} onClick={()=>leave(false)}>Отмена</button>
      {error&&<p role="alert">Не удалось изменить список.</p>}
    </div>:<button className="an-text-action" data-community-leave onClick={()=>leave(true)}><LogOut size={15}/>Выйти из сообщества</button>)}
  </section>;
}
