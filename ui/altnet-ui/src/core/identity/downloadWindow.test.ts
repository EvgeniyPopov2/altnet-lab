import {afterEach,describe,expect,it,vi} from "vitest";
import {DownloadWindow,InterruptedRead} from "./downloadWindow";
import {collectPair,stripeWidth} from "./stripes";

const peers=[0,1,2,3,4,5].map(lane=>({lane,lanes:6,id:String(lane),device:String(lane)}));
const width=stripeWidth(6);

afterEach(()=>{vi.restoreAllMocks();vi.useRealTimers();});

describe("Адаптивное получение вложений",()=>{
  it("сравнивает байты за время, ограничивает рост и уменьшает диапазон на медленном пути",async()=>{
    let now=0;
    vi.spyOn(performance,"now").mockImplementation(()=>now);
    const w=new DownloadWindow(()=>{});
    function read(i:number,n:number,ms:number){
      return w.measure(peers[i],n*width,async()=>{now+=ms;return new ArrayBuffer(n*width);});
    }
    await read(0,8,16000);
    await read(1,1,500);
    await read(2,8,1000);
    expect(w.order(peers.slice(0,3))).toEqual([peers[2],peers[1],peers[0]]);
    w.advance(width);
    expect(w.span(16)).toBe(4);
    await read(0,4,7800);
    w.advance(width);
    expect(w.span(16)).toBe(4);
    await read(0,4,500);
    w.advance(width);
    expect(w.span(16)).toBe(8);
    expect(w.span(3)).toBe(3);
    await expect(w.measure(peers[0],width,async()=>new ArrayBuffer(17))).rejects.toThrow();
  });

  it.each([1,2] as const)("после двух обрывов запрашивает только недостающую роль, потоков %i",async parallel=>{
    vi.useFakeTimers();
    const w=new DownloadWindow(()=>{});
    const calls:number[]=[];
    const task=collectPair(peers.slice(0,4),8,async p=>{
      calls.push(p.lane!);
      if(p.lane===0&&calls.filter(x=>x===0).length<3)throw new InterruptedRead();
      return new ArrayBuffer(8*width);
    },6,parallel,w.times,w);
    await vi.advanceTimersByTimeAsync(999);
    expect(calls.slice().sort()).toEqual([0,1,2,3]);
    await vi.advanceTimersByTimeAsync(2001);
    const result=await task;
    expect(result.pair).toHaveLength(4);
    expect(result.failed.size).toBe(0);
    expect(calls.slice(4)).toEqual([0,0]);
    w.advance(width);
    expect(w.span(8)).toBe(4);
  });

  it("немедленно использует запасную роль и не повторяет отказы доступа",async()=>{
    const w=new DownloadWindow(()=>{});
    const calls:number[]=[];
    const result=await collectPair(peers,1,async p=>{
      calls.push(p.lane!);
      if(p.lane===0)throw new InterruptedRead();
      if(p.lane===1)throw Error("Отказ");
      return new ArrayBuffer(width);
    },6,2,w.times,w);
    expect(calls.slice().sort()).toEqual([0,1,2,3,4,5]);
    expect([...result.failed]).toEqual([peers[1]]);
    expect(result.pair).toHaveLength(4);
  });


  it("выбирает четыре быстрых роли из шести и заменяет замедлившуюся без лишних чтений",async()=>{
    let now=0;
    vi.spyOn(performance,"now").mockImplementation(()=>now);
    const w=new DownloadWindow(()=>{});
    const latency=[1500,1200,900,600,300,150];
    async function round(){
      const calls:number[]=[];
      const {pair}=await collectPair(peers,8,async p=>{
        calls.push(p.lane!);
        now+=latency[p.lane!];
        return new ArrayBuffer(8*width);
      },6,1,w.times,w);
      expect(pair.length).toBe(4);
      expect(new Set(calls).size).toBe(4);
      w.advance(width);
      return calls.sort();
    }
    expect(await round()).toEqual([0,1,2,3]);
    expect(await round()).toEqual([1,2,3,4]);
    expect(await round()).toEqual([2,3,4,5]);
    latency[2]=7500;
    expect(await round()).toEqual([2,3,4,5]);
    expect(await round()).toEqual([1,3,4,5]);
  });

  it("при общем обрыве повторяет только после паузы и не запускает новых запросов после отзыва",async()=>{
    vi.useFakeTimers();
    const ctrl=new AbortController();
    const w=new DownloadWindow(()=>ctrl.signal.throwIfAborted(),[ctrl.signal]);
    let calls=0;
    const task=collectPair(peers.slice(0,4),2,async()=>{
      ++calls;
      throw new InterruptedRead();
    },6,2,w.times,w);
    const stopped=expect(task).rejects.toMatchObject({name:"AbortError"});
    await vi.advanceTimersByTimeAsync(999);
    expect(calls).toBe(4);
    await vi.advanceTimersByTimeAsync(1);
    expect(calls).toBe(8);
    ctrl.abort();
    await stopped;
    await vi.runAllTimersAsync();
    expect(calls).toBe(8);
  });

  it("останавливает ожидание при блокировке, ограничивает число повторов",async()=>{
    vi.useFakeTimers();
    const ctrl=new AbortController();
    const cancel=new DownloadWindow(()=>{},[ctrl.signal]);
    const stopped=expect(cancel.retry()).rejects.toMatchObject({name:"AbortError"});
    ctrl.abort();
    await stopped;
    expect(vi.getTimerCount()).toBe(0);
    const w=new DownloadWindow(()=>{});
    for(let i=0;i<5;i++){
      const retry=w.retry();
      await vi.runAllTimersAsync();
      await retry;
    }
    await expect(w.retry()).rejects.toThrow(InterruptedRead);
    for(let i=0;i<7;i++){
      w.advance(width);
      const retry=w.retry();
      await vi.runAllTimersAsync();
      await retry;
    }
    w.advance(width);
    await expect(w.retry()).rejects.toThrow(InterruptedRead);
  });
});
