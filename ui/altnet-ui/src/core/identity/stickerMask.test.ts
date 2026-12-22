import {subject} from "./subject";
import {it,expect} from "vitest";
import {brush,alphaOf,cutBackground,trimMask} from "./stickerMask";
import {icons,findEmoji,initialEmoji,changeEmoji} from "./emoji";
it("границы, изолированный остров того же цвета, локальное удаление, восстановление и кадрирование",()=>{
  const data=new Uint8ClampedArray(7*7*4).fill(255),p={data,width:7,height:7};
  for(let x=1;x<6;x++)for(let y=1;y<6;y++)if(x!==3||y!==3)data[(x+y*7)*4]=0;
  const mask=alphaOf(p),cut=cutBackground(p,mask,20);
  expect(trimMask(cut,7)).toEqual({x:1,y:1,width:5,height:5});
  expect(cut[24]).toBe(255);
  const local=cutBackground(p,cut,20,24);
  expect(local[24]).toBe(0);
  expect(cut[24]).toBe(255);
  brush(p,local,3,3,1,true);
  expect(local[24]).toBe(255);
  brush(p,local,3,3,1,false);
  expect(local[24]).toBe(0);
  expect(mask[0]).toBe(255);
  expect(()=>trimMask(new Uint8ClampedArray(4),2)).toThrow();
  expect(()=>cutBackground(p,mask,20,99)).toThrow();
  expect(()=>cutBackground({...p,data:data.fill(255)},mask,50)).toThrow();
});
it("на градиентном фоне выбирает большую фигуру или указанную вторую",()=>{
  const data=new Uint8ClampedArray(96*64*4),frame={data,width:96,height:64};
  for(let y=0;y<64;y++)for(let x=0;x<96;x++){
    const inside=x>=26&&x<70&&y>=10&&y<54;
    data.set(inside?[230,50,80,255]:x>74&&x<90&&y>20&&y<40?[248,219,24,255]:[12+x,100+y,180,255],(y*96+x)*4);
  }
  const first=subject(frame),second=subject(frame,30*96+83);
  expect(first[30*96+43]).toBe(255);
  expect(first[30*96+83]).toBe(0);
  expect(first[400]).toBe(0);
  expect(second[30*96+83]).toBe(255);
  expect(second[30*96+43]).toBe(0);
  expect(()=>subject(frame,0)).toThrow();
});
it("поиск, группы, недавние, избранное, варианты эмодзи",()=>{
  let prefs=initialEmoji();
  expect(icons.length).toBeGreaterThan(1800);
  expect(findEmoji(0,"ракета",prefs)[0].icon).toBe("🚀");
  expect(findEmoji(1,"",prefs).find(x=>x.icon==="👋")?.tones).toContain("👋🏽");
  for(const item of icons.slice(0,55))prefs=changeEmoji(prefs,{recent:item.icon});
  expect(findEmoji(-2,"",prefs)).toHaveLength(40);
  prefs=changeEmoji(prefs,{star:"🚀"});
  expect(findEmoji(-1,"",prefs)[0].icon).toBe("🚀");
  expect(changeEmoji(prefs,{clear:true}).recent).toEqual([]);
  expect(()=>changeEmoji(prefs,{tone:99})).toThrow();
  expect(()=>changeEmoji(prefs,{star:"abc"})).toThrow();
});
