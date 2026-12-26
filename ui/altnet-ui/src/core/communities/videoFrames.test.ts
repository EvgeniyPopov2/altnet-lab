import {it,expect,describe} from "vitest";
import {assessFrame,bestFrames,frameTimes,filmFrames} from "./videoFrames";
import {artSize} from "./videoArtwork";

const [w,h]=artSize(false);
function pixels(shade:(x:number,y:number)=>number){
  const p=new Uint8ClampedArray(w*h*4);
  for(let i=0;i<w*h;i++){
    const c=shade(i%w,Math.floor(i/w));
    p.set([c,c,c,255],i*4);
  }
  return p;
}
describe("Автоматические обложки",()=>{
  it("исключает пустые и засвеченные кадры, предпочитает резкие детали в центре",()=>{
    for(const n of [0,8,121,242,255])expect(assessFrame(pixels(()=>n))).toBeNull();
    expect(assessFrame(pixels((x,y)=>x<2&&y<6?255:2))).toBeNull();
    expect(()=>assessFrame(new Uint8ClampedArray(128))).toThrow();
    const scene=(left:number)=>assessFrame(pixels((x,y)=>x>=left&&x<left+22?(x+y)%2?220:30:120))!;
    expect(scene(47).score).toBeGreaterThan(scene(1).score);
  });
  it("собирает максимум три разных ракурса, отдаёт приоритет лучшему дублю",()=>{
    const sample=(n:number,v:number)=>({signature:new Uint8Array(432).fill(v),cover:String(n),score:n,at:n});
    expect(bestFrames([sample(1,20),sample(3,120),sample(4,25),sample(2,60),sample(0,200)]))
      .toEqual([4,3,2].map(n=>({cover:String(n),at:n})));
    expect(bestFrames([])).toEqual([]);
  });
  it("ограничивает число декодирований, исключает заставку и финал",()=>{
    for(const duration of [-1,0,Infinity,NaN])expect(frameTimes(duration)).toEqual([]);
    expect(frameTimes(.5)).toEqual([.25]);
    const picks=frameTimes(7200);
    expect(picks).toHaveLength(10);
    expect(picks[0]).toBeGreaterThan(360);
    expect(picks.at(-1)).toBeLessThan(6840);
  });
  it("при отмене не запускает декодер",async()=>{
    const c=new AbortController();c.abort();
    await expect(filmFrames({} as File,1,c.signal)).rejects.toMatchObject({name:"AbortError"});
  });
});
