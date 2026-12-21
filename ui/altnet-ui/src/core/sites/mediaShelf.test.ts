import {describe,expect,it} from "vitest";
import {movieIndex,plainCues} from "../identity/privateFilm";
import {editShelf,emptyShelf,readShelf} from "./movieShelf";
import {mediaLink,openMediaTab} from "./mediaLinks";

const clip={cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"Волны",kind:"music" as const};
const other={...clip,cid:clip.cid.replace("ie2","id2"),title:"Зима"};
const name="Вечер";
const encoder=new TextEncoder();
function info(overrides:Record<string,unknown>={}){
  const data=encoder.encode(JSON.stringify({levels:[{height:2160,sizes:[512]}],ms:7200,audio:2,subs:[80],...overrides}));
  const prefix=new Uint8Array(12+data.length);
  prefix.set(encoder.encode("ALTVOD2\n"));
  new DataView(prefix.buffer).setUint32(8,data.length);
  prefix.set(data,12);
  return movieIndex(prefix,4096);
}
describe("Медиатека AltNet",()=>{
  it("оставляет идентификатор записи без параметров перехода",()=>{
    expect(mediaLink("https://youtu.be/0123456789A?si=abc")).toBe("https://www.youtube.com/watch?v=0123456789A");
    expect(mediaLink("https://m.tiktok.com/@demo/video/87654321?invite=abc")).toBe("https://www.tiktok.com/@demo/video/87654321");
    const link={url:"https://soundcloud.com/demo/demo?source=x",title:"Запись"};
    const saved=editShelf(emptyShelf(),{op:"link",link});
    expect(editShelf(saved,{op:"link",link}).links).toEqual([{...link,url:"https://soundcloud.com/demo/demo"}]);
    expect(editShelf(saved,{op:"link",link,remove:true})).toEqual(emptyShelf());
  });
  it("не открывает внешние адреса из быстрого профиля и отклоняет подмену домена",async()=>{
    for(const url of ["https://www.youtube.com.example.org/","https://127.0.0.1/","http://soundcloud.com/",
      "https://a@www.twitch.tv/","https://youtube.com:8080/","javascript:alert(1)","https://www.youtube.com/redirect?q=x"]){
      expect(()=>mediaLink(url)).toThrow();
      expect(()=>readShelf({...emptyShelf(),links:[{url,title:"A"}]})).toThrow();
    }
    await expect(openMediaTab("https://www.twitch.tv/","fast")).rejects.toThrow();
  });
  it("сохраняет порядок, не добавляет дубликаты и не изменяет предыдущую версию",()=>{
    const first=editShelf(emptyShelf(),{op:"playlist",name,first:clip});
    expect(()=>editShelf(first,{op:"playlist",name:"вечер"})).toThrow();
    const second=editShelf(first,{op:"track",name,clip:other});
    expect(editShelf(second,{op:"track",name,clip})).toEqual(second);
    const top=editShelf(second,{op:"track",name,clip:other,move:-1});
    expect(top.playlists?.[0].items).toEqual([other,clip]);
    expect(second.playlists?.[0].items).toEqual([clip,other]);
    expect(()=>editShelf(top,{op:"track",name,clip:other,move:-1})).toThrow();
    expect(editShelf(top,{op:"track",name,clip:other,remove:true})).toEqual(first);
    expect(editShelf(top,{op:"playlist",name,remove:true})).toEqual(emptyShelf());
  });
  it("проверяет размеры и номера потоков до чтения фрагментов",()=>{
    expect(info()).toMatchObject({audio:2,levels:[{height:2160}],subs:[{size:80}],music:false});
    expect(info({levels:[{height:0,sizes:[51]}],subs:[],audio:1}).music).toBe(true);
    for(const o of [{audio:5},{subs:[2**21]},{subs:[4096]},{levels:[{height:0,sizes:[2]}]},
      {levels:[{height:2161,sizes:[2]}]},{levels:[{height:1080,sizes:[2,3]}]}])expect(()=>info(o)).toThrow();
  });
  it("показывает только текст подходящих по времени реплик",()=>{
    const data=encoder.encode("1\r\n00:00:02,000 --> 00:00:03,300\r\n<i>Эфир</i>{\\b1}\r\n\r\n2\r\n00:01:00,000 --> 00:00:59,000\r\nневозможно");
    expect(plainCues(data)).toEqual([{start:2,end:3.3,text:"Эфир"}]);
    expect(()=>plainCues(new Uint8Array([0xff]))).toThrow();
    expect(()=>plainCues(new Uint8Array(2**20+1))).toThrow();
  });
});
