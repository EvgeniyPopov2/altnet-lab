import {describe,it,expect} from "vitest";
import {replacement,riskMessage} from "./reserve";
import {smallTeam,teamWithReserve} from "./custodians";

describe("Дежурный хранитель",()=>{
  it("подбирает до двух разрешённых резервов от разных владельцев",()=>{
    const pool=Array.from({length:16},(_,i)=>({id:String(i>>1),device:String(i),
      label:"Устройство",latency:i,capacity:2048,permanent:i<4,resilient:true}));
    const team=teamWithReserve(pool,1024);
    expect(new Set(team.map(p=>p.id)).size).toBe(8);
    expect(team.slice(6).map(p=>p.permanent)).toEqual([true,true]);
    expect(teamWithReserve(pool.slice(0,14),2048)).toHaveLength(7);
    expect(teamWithReserve(pool.slice(0,12),1024)).toHaveLength(0);
    expect(teamWithReserve(pool.map(p=>({...p,permanent:false})),1)).toHaveLength(0);
    expect(teamWithReserve(pool.map(p=>({...p,resilient:false})),1)).toHaveLength(0);
  });
  it("оставляет автономную службу в резерве для обеих схем",()=>{
    const peers=Array.from({length:8},(_,n)=>({id:String(n),device:String(n),label:"Тест",
      latency:n,capacity:2048,permanent:true,resilient:true,autonomous:n===0||n===2}));
    expect(smallTeam(peers,1024).at(-1)?.autonomous).toBe(true);
    expect(smallTeam(peers.slice(0,3),1024)).toHaveLength(3);
    expect(teamWithReserve(peers,1024).slice(6).map(p=>p.device)).toEqual(["0","2"]);
  });
  it("при любой паре отказов выбирает разные части после повторной проверки",()=>{
    for(let i=0;i<6;i++)for(let j=i+1;j<6;j++){
      const ready=new Set([0,1,2,3,4,5].filter(n=>n!==i&&n!==j));
      for(const seat of [6,7]){
        const misses=new Map();
        expect(replacement("f",seat,6,ready,misses,100)).toBeUndefined();
        expect(replacement("f",seat,6,ready,misses,60099)).toBeUndefined();
        expect(replacement("f",seat,6,ready,misses,60100)).toBe(seat===6?i:j);
      }
    }
  });
  it("сбрасывает ожидание после восстановления, смены состояния и сна",()=>{
    const misses=new Map();
    const run=(t:number,n=5,working=false)=>replacement("f",7,6,new Set([0,1,2,3,4,5].slice(0,n)),misses,t,working);
    expect(run(0)).toBeUndefined();
    expect(run(70000,6)).toBeUndefined();
    expect(run(200000)).toBeUndefined();
    expect(run(380000,5,true)).toBeUndefined();
    expect(run(400000)).toBeUndefined();
    expect(run(1200000)).toBeUndefined();
    expect(run(1379999)).toBeUndefined();
    expect(run(1380000)).toBe(5);
    expect(run(1400000,3)).toBeUndefined();
    expect(misses.size).toBe(0);
  });
  it("не учитывает ожидающий резерв как готовую часть",()=>{
    expect(riskMessage(3,6,2)).toContain("Недостаточно");
    expect(riskMessage(4,6,1)).toContain("без запаса");
    expect(riskMessage(6,6,0)).toContain("двух");
    expect(riskMessage(2,3,0)).toContain("без запаса");
  });
});
