import { useId, useLayoutEffect, useRef } from "react";
import { ArrowUpRight, Check, ChevronDown, Hash } from "lucide-react";
import { stationName, stationChannels } from "./northStation";
import "./foldInvitation.css";

type Props = {
  joined: boolean; expanded: boolean; onExpand: () => void; onJoin: () => void; onOpen: () => void;
};

function BeaconPrint() {
  return <svg className="fi-print" viewBox="0 0 150 90" fill="none" aria-hidden="true" focusable="false">
    <g stroke="currentColor" opacity=".4" strokeWidth=".8">
      {[14, 22, 30, 38, 46, 54, 62].map(radius => <circle key={radius} cx="88" cy="34" r={radius}/>)}
    </g>
    <path d="m0 89 30-13 9 2 29-10 17 2 9-8 26 10 29-5 12 6v17H0Z" fill="var(--fi-sea)"/>
    <path d="m76 68 5-29h13l5 31-10-3zM78 37h18v3H78zm4-3v-8h10v8h-2v-6h-6v6zm-4-9 9-7 9 7zm3 9h12v3H81z" fill="currentColor"/>
    <path d="m84 48 8-4 1 5-10 5Z" fill="var(--fi-sea)"/>
    <path d="m21 75 18-5 20 2 13-6m27 5 16 3 24-4" stroke="currentColor" strokeWidth="1.3"/>
  </svg>;
}

export default function FoldInvitation({ joined, expanded, onExpand, onJoin, onOpen }: Props) {
  const detailsId = useId();
  const card = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (expanded) card.current?.scrollIntoView({ block: "nearest" });
  }, [expanded]);
  return <article ref={card} className="fi-card" aria-label={"Приглашение в сообщество «" + stationName + "»"}>
    <button className="fi-cover" type="button" aria-expanded={expanded} aria-controls={detailsId} onClick={onExpand}>
      <span className="fi-address"><small>{joined && !expanded ? "Вы в сообществе" : "Приглашение от Майи"}</small><strong>{stationName}</strong></span>
      <BeaconPrint/><span className="fi-corner" aria-hidden="true"/><ChevronDown className="fi-chevron" size={17} aria-hidden="true"/>
    </button>
    <div id={detailsId} className="fi-inside" hidden={!expanded}>
      <p>Полевые записи и короткие волны северного побережья.</p>
      <ul aria-label="Каналы сообщества">{stationChannels.map(channel => <li key={channel.id}><Hash size={15} aria-hidden="true"/>{channel.title}</li>)}</ul>
      <div className="fi-foot">
        <span className="fi-state" role="status">{joined ? <><Check size={14} aria-hidden="true"/>Вы в сообществе</> : "Локальная дизайн-проба"}</span>
        <button type="button" className="fi-action" onClick={joined ? onOpen : onJoin}>{joined ? "Открыть «У причала»" : "Вступить"}<ArrowUpRight size={15} aria-hidden="true"/></button>
      </div>
    </div>
  </article>;
}
