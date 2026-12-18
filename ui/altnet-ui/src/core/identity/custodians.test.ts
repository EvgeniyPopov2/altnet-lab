import {describe,it,expect} from "vitest";
import {choose,sample,distinctSample,observation} from "./custodians";

describe("Подбор хранителей",()=>{
  const pool=Array.from({length:5000},(_,i)=>({id:"owner"+Math.floor(i/2),device:"device"+i,
    label:"Устройство",latency:i+1,capacity:2048}));
  it("ограничивает число запросов и распределяет разные отправки",()=>{
    expect(sample(pool,"one")).toHaveLength(6);
    expect(sample(pool,"two")).not.toEqual(sample(pool,"one"));
    expect(sample(pool,"one")).toEqual(sample(pool,"one"));
  });
  it("различает владельцев и учитывает место и время ответа",()=>{
    expect(choose(pool.slice(0,8),2048)).toEqual([pool[0],pool[2]]);
    expect(choose(pool.slice(0,2),2048)).toEqual([pool[0]]);
    expect(choose([{...pool[0],capacity:0},pool[4],pool[3]],1)).toEqual([pool[3],pool[4]]);
    expect(choose(pool,2049)).toEqual([]);
  });
});

it("не позволяет устройствам одного владельца вытеснить все остальные",()=>{
  const pool=Array.from({length:200},(_,i)=>({id:i<6?"distinct"+i:"one",device:String(i)}));
  expect(new Set(distinctSample(pool,"large",12).map(p=>p.id)).size).toBe(7);
});
it("учитывает доступность, повторно находит части и забывает всё при блокировке",()=>{
  const ctrl=new AbortController();
  const history=observation(ctrl.signal,"fast"),other=observation(ctrl.signal,"anon");
  const pool=Array.from({length:400},(_,i)=>({id:String(i),device:String(i),capacity:4096,label:"",latency:i+1}));
  for(const p of pool.slice(-6))history.note(p,true,true);
  expect(other.score(pool[399])).toBe(0);
  expect(choose(pool,256,6)).toEqual(pool.slice(0,6));
  expect(choose(pool.map(p=>({...p,stability:history.score(p)})),256,6).map(p=>p.id)).toEqual(pool.slice(-6).map(p=>p.id));
  const next=observation(ctrl.signal,"fast");
  for(const p of pool.slice(-6))expect(next.lookup(pool,"next")).toContain(p);
  expect(next.lookup(pool,"next")).toHaveLength(12);
  next.note(pool[399],false,false);
  expect(history.score(pool[399])).toBeLessThan(0);
  ctrl.abort();
  expect(next.score(pool[399])).toBe(0);
  expect(history.score(pool[397])).toBe(0);
});
