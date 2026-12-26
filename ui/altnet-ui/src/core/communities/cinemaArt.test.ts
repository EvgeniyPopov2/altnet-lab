import {describe,expect,it} from "vitest";
import {base64url} from "multiformats/bases/base64";
import {encodeCinema,frameSize,readCinema} from "./cinemaArt";
import {dimensions,posterPixels} from "./videoEditions";

describe("Подписанные изображения кино",()=>{
  it.each([false,true])("сохраняет градиенты и ограничивает размер, миниатюра %s",small=>{
    const [w,h]=frameSize(small);
    const raw=new Uint8ClampedArray(w*h*4);
    for(let i=0;i<w*h;i++)raw.set([i%w*255/w,Math.floor(i/w)*255/h,i%w*190/w,255],i*4);
    const encoded=encodeCinema(raw,small),output=new Uint8ClampedArray(raw.length);
    const bytes=readCinema(encoded,small,output);
    expect(bytes.length).toBeLessThanOrEqual(small?500:3400);
    expect(raw.reduce((s,n,i)=>s+Math.abs(n-output[i]),0)/raw.length).toBeLessThan(4);
    if(!small){
      expect(dimensions(false,encoded)).toEqual([256,144]);
      expect(posterPixels(encoded)).toEqual(bytes);
    }
    const wrong=bytes.slice();wrong[2]=16;
    const tooMany=bytes.slice();tooMany.fill(240,2,7);
    const header=encoded.slice(0,3);
    for(const bad of [encoded+"A",encoded.slice(0,-2),header+base64url.encode(wrong),
      header+base64url.encode(tooMany),header+base64url.encode(new Uint8Array([...bytes,0]))]){
      expect(()=>readCinema(bad,small)).toThrow();
    }
    expect(()=>readCinema(encoded,!small)).toThrow();
    expect(()=>posterPixels(encoded,true)).toThrow();
    expect(()=>readCinema(encoded,small,new Uint8ClampedArray(16))).toThrow();
  });
  it("различает мелкие детали, которые теряются при усреднении до 128 × 72",()=>{
    const [w,h]=frameSize();
    const src=new Uint8ClampedArray(w*h*4),out=new Uint8ClampedArray(src.length);
    for(let i=0;i<w*h;i++){
      const n=i%w<32&&i<32*w?(i%2?200:40):120;
      src.set([n,n,n,255],4*i);
    }
    readCinema(encodeCinema(src),false,out);
    expect(out[4]-out[0]).toBeGreaterThan(110);
  });
  it("ограничивает сложность независимо от шумности входа",()=>{
    const raw=Uint8ClampedArray.from({length:256*144*4},(_,i)=>127+127*Math.sin(i*i*1.17));
    const encoded=encodeCinema(raw);
    expect(readCinema(encoded).length).toBeLessThanOrEqual(3400);
    expect(()=>encodeCinema(raw,true)).toThrow();
  });
});
