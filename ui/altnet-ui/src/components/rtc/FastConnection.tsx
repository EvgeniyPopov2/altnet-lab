import type { FastPeers, FastSurvey, LinkStatus } from "../../core/rtc/contactAir";
import "./fastConnection.css";

const formatRate=(kbps:number)=>kbps>=1000
  ? (kbps/1000).toLocaleString("ru-RU",{maximumFractionDigits:1})+" Мбит/с"
  : kbps+" кбит/с";

export default function FastConnection({peers,recommendations,disabled,changeExchange,survey,waiting=false,selected=0}:{
  disabled?:boolean; changeExchange?:(on:boolean)=>void;
  peers?:FastPeers; recommendations?:LinkStatus["recommendations"]; survey?:FastSurvey|null; waiting?:boolean; selected?:number;
}){
  const checking=selected>0 && (!survey || survey.running);
  const complete=!!survey && !checking && selected>0 && survey.checked===selected;
  const measured=complete && survey?.rtt && survey.up && survey.down;
  const level=complete ? survey?.level : undefined;
  const title=waiting?"Восстанавливаем связь":checking?"Проверяем связь для HD":
    selected && !complete?"HD пока не подтверждено":
    level===0?"Можно начать в HD":level===1?"Начнём с 540p":level===2?"Начнём с 360p":
    level!==undefined?"Приоритет голоса":peers?.ready?"Yggdrasil на связи":peers?"Подключаем пиры":"Yggdrasil";
  const bars=waiting?0:level!==undefined?Math.max(1,4-level):peers?.rtt
    ? peers.rtt<80?4:peers.rtt<180?3:peers.rtt<350?2:1:0;
  const detail=checking?"Проверка идёт без камеры и микрофона. Уже можно звонить.":
    selected && !complete?"Оценка доступна для "+(survey?.checked??0)+" из "+selected+". Качество уточним в звонке.":
    level===0?"Оценка для 720p · 30 кадров/с":level!==undefined?
    (survey?.reason==="latency"?"Долгий отклик":"Мало запаса скорости")+". Сохраняем разборчивость речи.":null;
  if(!peers && !selected && !waiting && !recommendations)return null;
  return <section className="fast-meter" aria-label="Качество соединения">
    <div className="fast-meter__headline">
      <span className="fast-meter__bars" data-bars={bars} aria-hidden="true">
        {[1,2,3,4].map(n=><i key={n} className={n<=bars?"on":""}/>)}
      </span>
      <strong role="status">{title}</strong>
      {peers && <span className="fast-meter__count">Пиры {peers.online} / {peers.total}</span>}
    </div>
    {measured ? <dl className="fast-meter__rates" aria-label="Оценка до собеседников">
      <div><dt>Отклик</dt><dd>{survey.rtt} мс</dd></div>
      <div><dt>Отправка</dt><dd>{formatRate(survey.up!)}</dd></div>
      <div><dt>Приём</dt><dd>{formatRate(survey.down!)}</dd></div>
    </dl>:null}
    {detail && <small>{detail}</small>}
    {peers && <small>{peers.backup?"Резерв в другой подсети":peers.shared?"Второй пир в той же подсети":peers.ready?"Резерв пока недоступен":"Проверяем доступность"}
      {!selected && peers.ready && peers.rtt ? " · до пира "+peers.rtt+" мс":""}</small>}
    {recommendations && <details className="fast-meter__exchange">
      <summary>{recommendations.enabled
        ? <>Точки от контактов · {recommendations.accepted}{recommendations.pending>0 && <> · <span>Ждут подтверждения · {recommendations.pending}</span></>}</>
        : "Обмен точками выключен"}</summary>
      <label><input type="checkbox" checked={recommendations.enabled} disabled={disabled}
        onChange={event=>changeExchange?.(event.currentTarget.checked)}/>Обмен точками входа</label>
      <small>Достаточно одного доверенного контакта или двух проверенных. При подключении пир видит ваш IP. Рабочие точки могут получить другие контакты.</small>
      <small>При выключении удалим полученные точки и отправим отзыв. Точки из приглашений останутся.</small>
    </details>}
  </section>;
}
