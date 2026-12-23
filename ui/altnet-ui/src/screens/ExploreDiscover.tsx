import Travel,{type TravelControls} from "./Travel";
import type {MediaTab} from "./MediaShelf";
import { useState } from "react";
import {CommunityEditor} from "./Community";
import type {Communities} from "../core/communities/useCommunities";
import { Compass, ListMusic, Plus } from "lucide-react";

type DiscoverProps={onSite?:import("./Discovery").OpenSite;media?:TravelControls;onMedia?:(tab?:MediaTab)=>void;hub:Communities;onOpenServer:(id:string,channel?:number,agenda?:boolean)=>void;openProfile:()=>void};
export default function ExploreDiscover({hub,media,onSite,onMedia,onOpenServer,openProfile}:DiscoverProps){
  const [creating,create]=useState(false),[error,fail]=useState(false);
  const {owner}=hub;
  if(!owner)return <>
    <div className="an-explore cm-head"><Compass size={32}/><div><h1>Путешествия</h1>
      <p>Откройте профиль, чтобы найти сообщества проверенных контактов.</p></div>
      <button className="cm-btn cm-primary" onClick={openProfile}>Открыть профиль</button></div>
  </>;
  return <section className="an-explore cm-page" aria-label="Каталог сообществ" data-communities={hub.profile}>
    <div className="cm-head">
      <div><h1>Путешествия</h1><p><span>Подборка на устройстве · </span>{hub.profile==="fast"?"Быстрый":"Анонимный"} профиль</p></div>
      {media&&onMedia&&<button type="button" className="cm-btn tr-pocket" aria-label="Плейлисты" onClick={()=>onMedia("Плейлисты")}><ListMusic size={19}/></button>}
      {owner.primary&&<button type="button" className="cm-btn cm-primary" aria-label="Создать сообщество" data-community-create aria-expanded={creating} onClick={()=>create(!creating)}><Plus size={16}/>Создать сообщество</button>}
    </div>
    {creating&&owner.primary&&<CommunityEditor key={owner.revision} owner={owner} profile={hub.profile}
      cancel={()=>create(false)} done={id=>{create(false);if(id)onOpenServer(id);}}/>}
    {hub.error&&<p role="alert">Список серверов недоступен. <button className="an-text-action" onClick={hub.retry}>Повторить</button></p>}
    {media&&onMedia&&<Travel hub={hub} onSite={onSite} media={media} open={onOpenServer} video={onMedia} profile={openProfile}/>}
    {!!hub.missing.length&&<details className="cm-missing"><summary>Недоступные серверы · {hub.missing.length}</summary>
      <p>Карточка недоступна, объявление снято или стоит отметка «Избегать». Можно убрать запись с устройства.</p>
      {hub.missing.map(id=><button type="button" key={id} className="cm-btn" data-community-forget onClick={()=>void hub.change({id,join:false}).catch(()=>fail(true))}>Убрать · {id.slice(0,8)} · {id.slice(-6)}</button>)}
      {error&&<p role="alert">Не удалось обновить список.</p>}
    </details>}
  </section>;
}
