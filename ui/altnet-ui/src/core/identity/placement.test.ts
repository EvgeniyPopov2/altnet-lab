import {describe,it,expect} from "vitest";
import {placement,spread,OutageHistory} from "./placement";
import type {Candidate} from "./custodians";

const make=(length:number):Candidate[]=>Array.from({length},(_,i)=>({
  id:"owner"+i,device:"d"+i,label:"",latency:i+1,six:true,resilient:true,permanent:true,capacity:128*1024**2
}));
const settings=(nets:number[],strict=false,machines:number[]=[])=>({strict,devices:Object.fromEntries(
  nets.map((network,i)=>["d"+i,{network,machine:machines[i]??0}]))});
const wire=18*1024**2;
describe("Размещение зашифрованных частей",()=>{
  it("отводит максимум две из шести частей одной сети, даже если она быстрее",()=>{
    const result=placement(make(9),wire,settings([1,1,1,1,1,2,2,3,3]));
    expect(result.count).toBe(6);
    expect(result.team).toHaveLength(8);
    expect(result.team.slice(0,6).map(p=>p.network)).toEqual([1,1,2,2,3,3]);
    expect(result.worst).toBe(2);
  });
  it("выбирает две из трёх вместо четырёх из шести, если это переживёт потерю сети",()=>{
    const {count,team}=placement(make(6),wire,settings([1,1,1,1,2,3]));
    expect(count).toBe(3);
    expect(team.slice(0,count).map(p=>p.network)).toEqual([1,2,3]);
  });
  it.each(["host","pin","id","device"] as const)("не путает профили на одном узле с разными хранилищами по %s",key=>{
    const candidates=make(6).map((p,i)=>({...p,[key]:"common"+Math.floor(i/2)}));
    const {count,team}=placement(candidates,wire,settings([]));
    expect(count).toBe(3);
    expect(team).toHaveLength(3);
    expect(new Set(team.map(p=>p[key])).size).toBe(3);
  });
  it("не назначает резерв на тот же компьютер даже в другой сети",()=>{
    const {team}=placement(make(7),wire,settings([1,2,3,4,5,6,7],false,[1,2,3,4,5,6,1]));
    expect(team).toHaveLength(6);
    expect(new Set(team.map(p=>p.machine)).size).toBe(6);
  });
  it("в строгом режиме не заполняет нехватку неизвестными или повторными сетями",()=>{
    const strict=settings([1,1,1,1,2,2,0,3],true);
    expect(spread(make(9),strict).slice(0,3).map(p=>p.device)).toEqual(["d0","d4","d7"]);
    const {team}=placement(make(9),wire,strict);
    expect(team.map(p=>p.network)).toEqual([1,2,3]);
    expect(placement(make(7),wire,strict).count).toBe(2);
    expect(placement(make(7),wire,settings([],true)).team).toHaveLength(0);
  });
  it("переживает отказ одной из трёх сетей для двух полных копий",()=>{
    const {team}=placement(make(5),4096,settings([1,1,1,2,3]));
    expect(team.map(p=>p.network)).toEqual([1,2]);
  });
  it("разносит после двух совместных сбоев, забывает старые и не считает общий обрыв",()=>{
    const history=new OutageHistory(),peers=["d0","d1"],start=performance.now()-180000;
    history.record(peers,[],start);
    history.record([],peers,start+30000);
    history.record(peers,[],start+60000);
    history.record(["d2"],peers,start+90000);
    history.record(["d2"],peers,start+91000);
    expect(history.linked("d0","d1")).toBe(false);
    history.record(peers,[],start+120000);
    history.record(["d2"],peers,start+150000);
    expect(history.linked("d0","d1")).toBe(true);
    expect(placement(make(3),1024,settings([]),history).team.map(p=>p.device)).toEqual(["d0","d2"]);
    expect(history.linked("d0","d1",start+1100000)).toBe(false);
    history.clear();
    expect(history.linked("d0","d1")).toBe(false);
  });
  it("пропускает неподходящие и не владеющие нужным форматом устройства",()=>{
    const pool=make(9);
    pool[0].capacity=0;pool[1].latency=NaN;pool[2].six=false;
    const {team}=placement(pool,wire,settings([]));
    expect(team.map(p=>p.device)).toEqual(pool.slice(3).map(p=>p.device));
  });
});
