import {describe,it,expect} from "vitest";
import {cut,peaks,stamp,tick,windowAt} from "./storyClip";
import {wave} from "./storyMusic";

describe("Монтаж музыки",()=>{
  it("оставляет только выбранную часть и сглаживает края, сохраняя исходник",async()=>{
    const source=new Int16Array(700*tick).fill(23000);
    source.fill(8000,650*tick,680*tick);
    const part=cut(source,{from:650,to:680,fade:4});
    expect(part.length).toBe(30*tick);
    expect(part[0]).toBe(0);expect(part.at(-1)).toBe(0);
    expect(part[tick*2]).toBe(4000);
    expect(part.every(x=>x<=8000)).toBe(true);
    expect(source[650*tick]).toBe(8000);
    const header=new DataView(await wave(part).arrayBuffer());
    expect(header.getUint32(40,true)).toBe(part.byteLength);
    expect(header.getUint32(24,true)).toBe(24000);
  });
  it("не выходит за границы и за минуту",()=>{
    expect(windowAt(5500,700,6000)).toEqual({from:5400,to:6000});
    expect(windowAt(-9,100,20)).toEqual({from:0,to:20});
    expect(stamp(5999)).toBe("9:59.9");
    const pcm=new Int16Array(610*tick);
    for(const [from,to,fade] of [[-1,8,2],[0,2,2],[0,601,2],[0,611,2],[0,200,31],[0,10.1,0]])
      expect(()=>cut(pcm,{from,to,fade})).toThrow();
    expect(peaks(new Int16Array([0,-32768,16384]),3)).toEqual([4,96,48]);
  });
});
