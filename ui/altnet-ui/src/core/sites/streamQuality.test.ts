import {describe,expect,it} from "vitest";
import {playbackState,StreamQuality} from "./streamQuality";

const state={reserve:10,rate:1,stalled:false};
function reader() {
  const selector=new StreamQuality([90_000,260_000,540_000]);
  const load=(level:number,bytes=512*1024,seconds=.32,failed=false)=>{
    selector.begin(level);
    if(bytes)selector.sample(bytes,seconds);
    selector.finish(level,2,seconds,1,failed,10);
  };
  return {selector,load};
}

describe("Качество по реальной доставке блоков",()=>{
  it("отбрасывает недопустимые подсказки плеера",()=>{
    expect(playbackState({reserve:NaN,rate:Infinity})).toEqual({reserve:0,rate:1,stalled:false});
    expect(playbackState({reserve:-5,rate:10})).toEqual({reserve:0,rate:4,stalled:false});
    expect(playbackState({reserve:6000,rate:-1})).toEqual({reserve:60,rate:.25,stalled:false});
  });
  it("не повышает качество по скорости работы кэша и мелким ответам",()=>{
    const {selector,load}=reader();
    for(let i=0;i<8;i++){
      load(0,i%2?0:512,.001);
      expect(selector.select(state,true)).toBe(0);
    }
  });
  it("переходит с 360p на 720p и 1080p только при достаточном запасе и новых замерах",()=>{
    const {selector,load}=reader();
    load(0);
    expect(selector.select(state,true)).toBe(0);
    load(0,0);
    expect(selector.select({...state,reserve:1},true)).toBe(0);
    expect(selector.select(state,true)).toBe(1);
    load(1,0);load(1,0);
    expect(selector.select(state,true)).toBe(1);
    load(1);
    expect(selector.select(state,true)).toBe(2);
    load(2);
    expect(selector.select({...state,stalled:true},true)).toBe(1);
  });
  it("оставляет запас под заголовок и полные пары блоков первого HD-перехода",()=>{
    const selector=new StreamQuality([57400,144000,290000]);
    // Первая пара приходит при открытии файла, до сборки фрагментов.
    selector.sample(524288,2);
    for(let i=0;i<3;i++){
      selector.begin(0);
      selector.finish(0,2,0.02,1,false,6);
    }
    // Для самой дорожки скорости достаточно. При 256 КиБ/с на три
    // чтения с открытием потребуется около 6 с без запаса на колебания.
    expect(selector.select({...state,reserve:6},true)).toBe(0);
    expect(selector.select({...state,reserve:8},true)).toBe(1);
    expect(selector.select({...state,reserve:8,rate:1.2},true)).toBe(0);
  });
  it("учитывает скорость воспроизведения и сбрасывает повышение при перемотке",()=>{
    const {selector,load}=reader();
    load(0,500000,1);load(0,0);
    expect(selector.select({...state,rate:2},true)).toBe(0);
    expect(selector.select(state,true)).toBe(1);
    expect(selector.select(state,false)).toBe(0);
    load(0,0);load(0,0);
    expect(selector.select(state,true)).toBe(0);
  });
  it("снижает качество при задержке, не застревает на нём после восстановления",()=>{
    const {selector,load}=reader();
    load(1);load(1);load(2);
    load(2,450000,2);
    expect(selector.select(state,true)).toBe(1);
    load(1);load(1);
    expect(selector.select(state,true)).toBe(1);
    load(1);
    expect(selector.select(state,true)).toBe(2);
    load(0,0,.15,true);
    expect(selector.select(state,true)).toBe(0);
  });
  it("восстанавливает HD после двух быстрых чтений, но не по кэшу и не при перегрузке",()=>{
    const {selector,load}=reader();
    load(0,512*1024,16);
    load(0);load(0,0);load(0,0);
    expect(selector.select(state,true)).toBe(0);
    load(0);
    expect(selector.select(state,true)).toBe(1);
    expect(selector.select({...state,overloaded:true},true)).toBe(0);
    load(1);load(1);
    expect(selector.select({...state,overloaded:true},true)).toBe(0);
    expect(playbackState({...state,overloaded:true}).overloaded).toBe(true);
    expect(playbackState({...state,overloaded:1 as unknown as boolean}).overloaded).toBeUndefined();
  });
  it("учитывает объём и время, холодное открытие и короткий хвост не сбрасывают качество",()=>{
    const {selector,load}=reader();
    load(0,512*1024,.35);load(0,512*1024,.33);
    expect(selector.select(state,true)).toBe(1);
    selector.begin(1);
    selector.sample(2*1024**2,1.8);
    selector.sample(20000,.2);
    selector.finish(1,2,2.1,1,false,10);
    expect(selector.select(state,true)).toBe(1);
    load(1);
    expect(selector.select(state,true)).toBe(2);
  });
  it("крупный пакет HD допускает больше времени только при запасе в плеере",()=>{
    for(const reserve of [0,10]){
      const {selector,load}=reader();
      load(2);
      selector.begin(2);selector.sample(2*1024**2,2);
      selector.finish(2,2,2,1,false,reserve);
      expect(selector.select({...state,reserve},true)).toBe(reserve?2:1);
    }
  });
});
