import {afterEach,describe,expect,it,vi} from "vitest";
import {readRanges,routeLoad,type ReadSlots} from "./rangeReader";
import {DownloadWindow,InterruptedRead} from "./downloadWindow";
import {collectPair,stripeWidth,type Provider} from "./stripes";

const peers=Array.from({length:6},(_,lane)=>({lane,id:String(lane),device:String(lane),lanes:6}));
const wait=(ms:number)=>new Promise(resolve=>setTimeout(resolve,ms));
const check=()=>{};
const bytes=(span:number,lanes=6)=>new ArrayBuffer(stripeWidth(lanes)*span);
afterEach(()=>{vi.useRealTimers();vi.restoreAllMocks();});

describe("Параллельное чтение диапазонов",()=>{
  it.each([true,false])("берёт запасную долю без повтора успешных запросов, обрыв %s",async interrupted=>{
    const window=new DownloadWindow(check),retry=vi.spyOn(window,"retry");
    const calls:number[]=[];
    let active=0;
    const extend=vi.fn(async()=>{
      expect(active).toBe(0);
      return [{...peers[0]},{...peers[5],lanes:3},peers[4],peers[5]];
    });
    const output:number[]=[];
    for await(const row of readRanges({peers:peers.slice(0,4),lanes:6,from:0,total:1,window,check,extend,
      read:async(p,_part,n)=>{
        active++;
        calls.push(p.lane!);
        await wait(p.lane===2?10:1);
        active--;
        if(p.lane===3)throw interrupted?new InterruptedRead():Error();
        return bytes(n);
      }})){
      output.push(...row.pair.map(([lane])=>lane));
    }
    expect(output.sort()).toEqual([0,1,2,4]);
    expect(calls.sort()).toEqual([0,1,2,3,4]);
    expect(extend).toHaveBeenCalledOnce();
    expect(retry).not.toHaveBeenCalled();
  });

  it("делит нагрузку между файлами и не выдаёт состояние иному профилю",async()=>{
    const session=new AbortController().signal;
    const a=routeLoad(session,"fast"),b=routeLoad(session,"fast");
    const span=bytes(8).byteLength;
    const w=new DownloadWindow(check);
    let now=0;
    vi.spyOn(performance,"now").mockImplementation(()=>now);
    for(const p of peers)await w.measure(p,span,async()=>{now+=p.lane===0?100:150;return bytes(8);});
    expect(w.order(peers,b.pending,span)[0]).toBe(peers[0]);
    await expect(a.run(peers[0],span,async()=>{
      expect(b.pending({...peers[0]})).toBe(span);
      expect(w.order(peers,b.pending,span)[0]).toBe(peers[1]);
      expect(routeLoad(session,"anon").pending(peers[0])).toBe(0);
      expect(routeLoad(new AbortController().signal,"fast").pending(peers[0])).toBe(0);
      throw new InterruptedRead();
    })).rejects.toThrow(InterruptedRead);
    expect(b.pending(peers[0])).toBe(0);
  });

  it.each([3,6] as const)("ограничивает очередь и пишет по порядку, включая хвост и докачку, ролей %i",async lanes=>{
    const checked:number[]=[],issued:number[]=[],busy=new Set<string>();
    const need=lanes===6?4:2;
    const pool=peers.slice(0,need).map(p=>({...p,lanes}));
    let overlap=false,conflict=false,peak=0,ahead=0;
    async function read(p:Provider,part:number,span:number){
      if(busy.has(p.device))conflict=true;
      busy.add(p.device);
      issued.push(part);
      peak=Math.max(peak,busy.size);
      if(!checked.length)ahead=Math.max(ahead,part);
      if(part===13&&busy.has("0"))overlap=true;
      await wait(!part||part===5&&p.lane===0?36:1);
      busy.delete(p.device);
      return bytes(span,lanes);
    }
    const job=readRanges({peers:pool,from:5,total:30,window:new DownloadWindow(check),lanes,read,check});
    for await(const row of job){
      expect(row.pair).toHaveLength(need);
      expect(new Set(row.pair.map(([lane])=>lane)).size).toBe(need);
      expect(row.span).toBe(row.part===29?1:8);
      checked.push(row.part);
    }
    expect(checked).toEqual([5,13,21,29]);
    expect(issued).toHaveLength(4*need);
    expect(overlap).toBe(true);
    expect(ahead).toBe(13);
    expect(peak).toBe(2);
    expect(conflict).toBe(false);
  });

  it("не читает лишнюю роль при обрыве, сохраняет остальные и сбрасывает неполный ответ",async()=>{
    vi.useFakeTimers();
    const seen:number[]=[];
    const job=readRanges({peers:peers.slice(0,4),from:0,total:24,lanes:6,check,window:new DownloadWindow(check),
      read:async(p,part,span)=>{
        if(part===0)seen.push(p.lane!);
        if(part===0&&p.lane===3&&seen.length===4)throw new InterruptedRead();
        return bytes(span);
      }});
    const result=job.next();
    await vi.advanceTimersByTimeAsync(999);
    expect(seen).toEqual([0,1,2,3]);
    await vi.advanceTimersByTimeAsync(1);
    expect((await result).value?.part).toBe(0);
    expect(seen).toEqual([0,1,2,3,3]);
    await job.return(undefined);
    const invalid=readRanges({peers,from:0,total:12,lanes:6,check,window:new DownloadWindow(check),
      read:async(p,_,span)=>p.lane===0?new ArrayBuffer(17):bytes(span)});
    expect((await invalid.next()).value?.sources.map(p=>p.lane)).not.toContain(0);
    await invalid.return(undefined);
  });

  it("при ограничении использует один слот, при паузе не продолжает",async()=>{
    let n=0,peak=0,requests=0;
    let limit:ReturnType<ReadSlots>=1;
    const job=readRanges({peers,check,window:new DownloadWindow(check),from:0,total:32,lanes:6,slots:()=>limit,
      read:async(_,__,span)=>{requests++;peak=Math.max(peak,++n);await wait(1);n--;return bytes(span);}});
    expect((await job.next()).value?.part).toBe(0);
    expect(peak).toBe(1);
    expect(requests).toBe(4);
    limit=2;
    expect((await job.next()).value?.part).toBe(8);
    expect(peak).toBe(2);
    limit=0;
    const count=requests;
    await expect(job.next()).rejects.toThrow("приостановлено");
    await wait(10);
    expect(requests).toBe(count);
  });

  it("не начинает новых запросов после отказа проверки предыдущего диапазона",async()=>{
    let requests=0;
    const job=readRanges({peers,check,window:new DownloadWindow(check),from:0,total:48,lanes:6,
      read:async(p,_,span)=>{requests++;await wait(p.lane===0?5:1);return bytes(span);}});
    const first=await job.next();
    expect(first.value?.part).toBe(0);
    const count=requests;
    await job.return(undefined);
    await wait(20);
    expect(requests).toBe(count);
  });

  it("использует свободный маршрут до истечения срока простоя, не продлевая его",async()=>{
    vi.useFakeTimers();
    const start=Date.now();
    vi.spyOn(performance,"now").mockImplementation(()=>Date.now()-start);
    const streams=new Map<Provider,{expires:number;left:number}>();
    let dials=0,blocks=0,received=0;
    async function read(p:Provider,_part:number,span:number){
      const stream=streams.get(p);
      const reuse=stream&&stream.expires>Date.now()&&stream.left>0;
      if(!reuse)dials++;
      await wait(550+1500*span+(reuse?0:4300));
      streams.set(p,{expires:Date.now()+12000,left:reuse?stream.left-1:15});
      received+=span;
      return bytes(span);
    }
    const job=async()=>{
      const window=new DownloadWindow(check);
      for await(const row of readRanges({peers,check,window,lanes:6,from:0,total:342,read})){
        expect(row.part).toBe(blocks);
        blocks+=row.span;
      }
    };
    const done=job();
    await vi.runAllTimersAsync();
    await done;
    expect(blocks).toBe(342);
    expect(received).toBe(4*blocks);
    // Воспроизводим переход на холодные соединения при опережении.
    // Бюджет в 64 открытия оставляет запас к стабильному режиму.
    expect(dials).toBeLessThanOrEqual(64);
  });

  it.each([
    {delay:[500,370,230,200],bound:false},
    {delay:[850,100,100,100],bound:true}
  ])("сравнивает равные объёмы при задержках $delay",async({delay,bound})=>{
    vi.useFakeTimers();
    const duration=async(pipeline:boolean)=>{
      const start=Date.now();
      const window=new DownloadWindow(check);
      let calls=0;
      const read=async(p:Provider)=>{calls++;await wait(delay[p.lane!]);return bytes(8);};
      const pool=peers.slice(0,4);
      const run=async()=>{
        if(pipeline){
          for await(const row of readRanges({peers:pool,from:0,total:80,lanes:6,check,window,read}))
            expect(row.pair).toHaveLength(4);
        }else for(let i=0;i<10;i++){
          const row=await collectPair(pool,8,read,6,2,window.times,window);
          expect(row.pair).toHaveLength(4);
          window.advance(stripeWidth(6));
        }
      };
      const finished=run();
      await vi.runAllTimersAsync();
      await finished;
      expect(calls).toBe(40);
      return Date.now()-start;
    };
    const previous=await duration(false);
    const next=await duration(true);
    // Если один обязательный путь занят без перерыва, быстрее его
    // физической пропускной способности получить файл нельзя.
    if(bound){expect(previous).toBe(8500);expect(next).toBe(previous);}
    else expect(next).toBeLessThan(previous);
  });
});
