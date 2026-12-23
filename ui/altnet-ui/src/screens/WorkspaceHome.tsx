import { ArrowRight, ArrowUpRight, MessageCircle, ShieldAlert, SlidersHorizontal } from "lucide-react";
import type {ServerItem} from "./Servers";
import {ProfileMark} from "../components/identity/ProfileCard";
import { useReplica } from "../components/identity/useReplica";
import type { ContactPreview } from "../core/identity/accountService";
import { MotifArtwork } from "../design/MotifArt";
import NetStatus from "../components/NetStatus";
import type { PrivacyProfile } from "../core/policy/types";

type Entry = { id: string; title: string; person: ContactPreview; subtitle?: string };
type Props = {
  available:boolean; contacts: Entry[]; servers: ServerItem[]; profile: PrivacyProfile; panic: boolean;
  openDm: (id: string) => void; openServer: (id: string) => void;
  explore: () => void; openProfile: () => void; security: () => void; changeProfile: (p: PrivacyProfile) => void;
};

export default function WorkspaceHome({ available, contacts, servers, profile, panic, openDm, openServer, explore, openProfile, security, changeProfile }: Props) {
  return <div className="an-overview">
    <section className="an-community-board" aria-labelledby="an-home-servers">
      <header className="flex-wrap gap-2"><h1 id="an-home-servers">Ваши сообщества</h1>
        <button className="an-text-action" type="button" onClick={explore}>Найти сообщество <ArrowUpRight size={16}/></button></header>
      {!servers.length&&<p>{panic?"Список скрыт на время паники.":available?"Здесь появятся серверы, к которым вы присоединились.":"Откройте профиль, чтобы увидеть свои серверы."}</p>}
      <div className="an-server-tiles">{servers.map(server => <button className="an-server-tile" type="button" key={server.id}
        onClick={() => openServer(server.id)} aria-label={'Открыть сервер ' + server.title} data-plate={server.callsign}>
        <span className="an-server-patch">{server.community?<ProfileMark person={server.community.person}/>:<MotifArtwork motif="callsign" roomId={server.callsign ?? "air"}/>}</span>
        <span className="an-tile-label">{server.title}<ArrowUpRight size={15} aria-hidden="true"/></span>
      </button>)}</div>
    </section>
    <div className="an-home-columns">
      <section className="an-card an-home-rooms" aria-labelledby="an-home-dms">
        <header><MessageCircle size={19} aria-hidden="true"/><h2 id="an-home-dms">Личные беседы</h2></header>
        {available&&contacts.length ? <HomeDialogs profile={profile} contacts={contacts} openDm={openDm}/> :
          <button type="button" className="an-text-action" onClick={panic?security:openProfile}>
            {panic?"Проверить режим паники":available?"Добавить контакт":"Открыть профиль"} <ArrowRight size={16}/></button>}
      </section>
      <section className="an-card an-home-network" aria-label="Сеть и профиль">
        <NetStatus profile={profile} onChangeProfile={changeProfile} available={available} panic={panic}/>
        <footer><button type="button" onClick={openProfile}><SlidersHorizontal size={15}/>Настройки профиля</button>
          <button type="button" onClick={security}><ShieldAlert size={15}/>{panic ? "Паника включена" : "Паника отключена"}</button></footer>
      </section>
    </div>
  </div>;
}

function HomeDialogs({profile,contacts,openDm}:Pick<Props,"profile"|"contacts"|"openDm">){
  const {data,error}=useReplica(profile);
  if(!data)return <p role="status">{error?"Не удалось прочитать список бесед.":"Загружаем беседы…"}</p>;
  const active=contacts.filter(c=>!data.preferences[c.id]?.archive);
  return active.length ? <>{active.map(dm => <button className="an-home-row" type="button" key={dm.id} onClick={() => openDm(dm.id)} aria-label={'Открыть беседу ' + dm.title}>
          <ProfileMark person={dm.person}/><span><strong>{dm.title}</strong><small>{dm.subtitle}</small></span><ArrowRight size={15}/>
        </button>)}</> : <p>Все беседы в архиве.</p>;
}
