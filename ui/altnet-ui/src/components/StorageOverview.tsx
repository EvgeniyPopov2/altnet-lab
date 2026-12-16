import {Activity, Boxes, Database, HardDrive, ShieldCheck, ShieldAlert} from "lucide-react";
import "./torCopies.css";

import {fmt,format} from "./storageFormat";

export type Item={cid:string;bytes:number;group?:number};
export type Space={online?:boolean;quota:number;reserve?:number;used:number|null;free?:number|null;additional:number;items?:Item[];relief?:boolean};
export type Health={target?:number;owners:number;full:number;groups:number[];available:boolean;tolerated:number;stable:boolean;stableGroups:number;stableFull:number;relief:number;validUntil:number|null};

export function SpaceMeter({usage:s,tor=false}:{usage:Space;tor?:boolean}){
  const used=s.used??0,items=s.items??[],parts=items.filter(i=>i.group!==undefined);
  const bytes=parts.reduce((sum,i)=>sum+i.bytes,0);
  const ready=s.online!==false&&s.used!==null;
  const share=(n:number)=>Math.min(100,n*100/Math.max(1,s.quota))+"%";
  const pct=s.quota?used*100/s.quota:0;
  const label=!ready?"Диск недоступен":!s.quota?"Раздача копий выключена":
    s.relief?"Автоприём приостановлен":!s.additional?"Нет места для новых копий":tor?"Раздача копий включена":"Место выделено";
  return <section className="tc-space" data-copy-space>
    <div className="tc-between">
      <strong className="tc-kicker"><HardDrive size={15}/>Место для сети</strong>
      <span className={"tc-indicator"+(!ready||s.relief||s.quota&&!s.additional?" warn":s.quota?" live":"")}>{label}</span>
    </div>
    <div className="tc-between tc-digits">
      <div><strong>{fmt(s.used)}</strong> {s.quota?"из "+fmt(s.quota):"на диске"}</div>
      {s.quota>0&&ready&&<b>{pct>0&&pct<.1?"< 0,1":format.format(pct)} %</b>}
    </div>
    <div className="tc-meter" aria-hidden="true">
      {ready&&s.quota>0&&<>
        <i style={{width:share(Math.max(0,used-bytes))}}/>
        <i style={{width:share(bytes)}}/>
        <i style={{width:share(s.additional)}}/>
      </>}
    </div>
    <div className="tc-metrics">
      <div>Можно добавить<b data-copy-available>{ready?fmt(s.additional):"—"}</b></div>
      <div>Свободно на диске<b>{ready?fmt(s.free):"—"}</b></div>
      <div>Резерв диска<b>{fmt(s.reserve)}</b></div>
    </div>
    {ready&&tor&&<div className="tc-legend">
      <span><Database size={14}/>Копии · {items.length-parts.length} · {fmt(used-bytes)}</span>
      <span><Boxes size={14}/>Пары · {parts.length} · {fmt(bytes)}</span>
      <span data-copy-count={items.length}>{items.length} / 256</span>
    </div>}
    {ready&&s.quota>0&&used>s.quota&&<p className="tc-warn">Сверх лимита {fmt(used-s.quota)}. Файлы сохранены.</p>}
    {ready&&s.quota>0&&s.free!=null&&s.free<=(s.reserve??0)&&<p className="tc-warn">Достигнут резерв диска. Новые копии не записываются.</p>}
    {s.relief&&<p data-copy-relief className="tc-warn">Контакты получат просьбу подстраховать копии. Текущие файлы остаются доступны. Приём возобновится, когда освободится место.</p>}
  </section>;
}

export function CopyGoal({target,stable,total}:{target?:number;stable:number;total:number}){
  const goal=target===3?3:2;
  const count=Math.max(0,Math.min(stable,goal));
  return <div className="tc-goal" data-copy-target={goal}>
    <strong>Полные копии · {total}</strong>
    <div className="tc-goal-track" aria-hidden="true">
      {Array.from({length:goal},(_,i)=><i key={i} className={i<count?"ready":""}/>)}
    </div>
    <span>Без перегрузки · {stable} · цель {goal}</span>
    {goal===3&&<div className="tc-demand"><Activity size={16} aria-hidden="true"/>
      <span>{count===goal?"Повышенный спрос. Три хранителя готовы.":"Повышенный спрос. Ищем дополнительного хранителя."}</span>
    </div>}
  </div>;
}

export function Resilience({health:h,striped=false,stored=false}:{health?:Health|null;striped?:boolean;stored?:boolean}){
  if(!h)return <p>Пока нет данных от проверенных контактов.</p>;
  const expired=h.validUntil!==null && h.validUntil<=Date.now();
  if(expired)return <p className="tc-warn">Подтверждения устарели. Ждём обновления от контактов.</p>;
  const balanced=striped?h.stableGroups>=3:h.stableFull>=(h.target??2);
  const Icon=h.tolerated?ShieldCheck:ShieldAlert;
  return <div data-copy-health={h.tolerated} className="tc-health">
    <strong className={h.tolerated?"":"tc-warn"}><Icon size={16}/>{!h.available?"Нет подтверждённого набора":h.tolerated?"Допустимо отключений — "+h.tolerated:"Без запаса на отключение"}</strong>
    {(striped||stored||h.groups.some(Boolean))&&<span>Владельцев · {h.owners}{"\u3000 Копий · "}{h.full}{"\u3000 Пар · "}{h.groups.filter(Boolean).length} из 3</span>}
    {h.relief>0&&<p className={!balanced?"tc-warn":""} data-copy-relief-count={h.relief}>Запросов на подстраховку · {h.relief}. {stored||h.target===3?"":balanced?"Резерв у других участников подтверждён.":"Идёт поиск свободного хранителя."}</p>}
    <small>Оценка по объявлениям за последние 150 с без учёта этого устройства. Несколько устройств владельца считаются вместе.</small>
  </div>;
}
