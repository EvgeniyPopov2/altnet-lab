import {useCallback,useLayoutEffect,useRef} from "react";
import type {Communities} from "../core/communities/useCommunities";
import {hosted} from "../core/communities/rooms";
import {receivedBoard} from "../core/communities/useChannels";
import {live,type Screening,type WatchRequest} from "../core/communities/cinema";

// Таймеры и слушатели остаются на месте при поступлении каждого отсчёта плеера.
export function useMediaEvent<A extends unknown[],R>(fn:(...args:A)=>R){
  const current=useRef(fn);
  useLayoutEffect(()=>{current.current=fn;},[fn]);
  return useCallback((...args:A)=>current.current(...args),[]);
}

// Только подписанная лента выбранного владельца может двигать часы присоединившегося зрителя.
export function currentCinema(hub:Communities|undefined,r:WatchRequest):Screening|undefined{
  const row=hub?.rows.find(c=>c.id===r.server&&c.tag===r.tag&&c.joined);
  if(!row||!hub?.owner||hub.scope!==r.scope||!hub.channels.state||hub.channels.error)return;
  const state=hub.channels.state;
  let film;
  if(r.guest){
    const l=receivedBoard(state,row);
    const b=l?.packet;
    if(row.mine||l?.device!==r.guest.device||b?.kind!=="board"||b.epoch!==r.guest.epoch||b.chat===undefined||b.role==="removed")return;
    film=b.cinema;
  }else if(row.mine&&hub.owner.primary)film=hosted(state,row.tag).cinema;
  if(film&&(!r.guest||r.guest.session===film.session)&&film.cid===r.cid&&film.channel===r.channel&&live(film))return film;
}
