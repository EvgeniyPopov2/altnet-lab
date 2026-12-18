import {describe,it,expect} from "vitest";
import {choose,sample} from "./custodians";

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
