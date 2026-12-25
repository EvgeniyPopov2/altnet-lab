import {describe,it,expect} from "vitest";
import {channelClips,editShelf,emptyShelf,readShelf,recommendations,resumeAt,videoSelection} from "./movieShelf";
import type {ProfileView} from "../identity/accountService";

const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
const clip={cid,title:"Север"};
const person=(digit:string)=>({id:digit.repeat(64),displayName:"Север",fingerprint:"",callsign:"звезда",revision:1,devices:[],
  showcase:{glyph:"wave" as const,palette:"lime" as const,bio:"",items:[videoSelection(clip,"altdev")]}});
const owner:ProfileView={...person("1"),showcase:undefined,contacts:[person("2"),person("3")],deviceId:"",primary:true};

describe("Видеоподборки",()=>{
  it("оставляет обычные сайты вне канала, принимает только канонические CID",()=>{
    const c=person("2");
    c.showcase.items.push(clip,{title:"▶ ещё",cid:"https://invalid.invalid"});
    expect(channelClips(c)).toEqual([{...clip,channel:c,tag:"altdev"}]);
    expect(()=>videoSelection(clip,"x y")).toThrow();
    expect(()=>videoSelection({...clip,cid:"ipfs://"+cid})).toThrow();
    expect(videoSelection({...clip,title:"#wt не метка"}).title).toBe("▶ не метка");
    expect(videoSelection({...clip,title:"🚀".repeat(90)},"mid").title.length).toBeLessThanOrEqual(60);
  });
  it("учитывает отметки и подписки, одинаковые CID не накручивают выдачу",()=>{
    const followed=owner.contacts[1].id;
    const shelf=editShelf(emptyShelf(),{op:"follow",id:followed,value:true});
    expect(recommendations(owner,shelf,[])).toHaveLength(1);
    expect(recommendations(owner,shelf,[])[0].channel?.id).toBe(followed);
    expect(recommendations(owner,shelf,[],{tag:"wt"})).toEqual([]);
    const avoid={kind:"content" as const,id:cid,label:"",mark:"blocked" as const};
    expect(recommendations(owner,shelf,[avoid],{following:true})).toEqual([]);
    expect(recommendations(owner,shelf,[{...avoid,mark:"caution"}])).toEqual([]);
    expect(recommendations(owner,shelf,[{...avoid,id:followed,kind:"person"}],{following:true})).toEqual([]);
    expect(recommendations(owner,emptyShelf(),[{...avoid,id:followed,kind:"person",mark:"trusted"}])[0].channel?.id).toBe(followed);
    expect(editShelf(shelf,{op:"follow",id:followed,value:false}).following).toEqual([]);
  });
  it("разделяет сохранённые ссылки и историю, не продолжает после конца",()=>{
    const saved=editShelf(emptyShelf(),{op:"save",clip,value:true});
    const watched=editShelf(saved,{op:"watch",clip:{...clip,at:12.75,duration:23}});
    expect(resumeAt(watched.history[0])).toBe(12.75);
    const complete=editShelf(watched,{op:"watch",clip:{...clip,at:23,duration:23}});
    expect(complete.history).toHaveLength(1);
    expect(resumeAt(complete.history[0])).toBe(0);
    expect(editShelf(complete,{op:"forget",cid})).toEqual(saved);
    expect(editShelf(complete,{op:"forget"})).toEqual(saved);
    const mixed=editShelf(complete,{op:"watch",clip:{cid:cid.slice(0,-2)+"aa",kind:"music",title:"Эхо",at:6,duration:28}});
    expect(editShelf(mixed,{op:"forget",section:"music"})).toEqual(complete);
    expect(editShelf(mixed,{op:"forget",section:"video"}).history).toEqual([mixed.history[0]]);
    expect(()=>readShelf({...saved,saved:[clip,clip]})).toThrow();
    expect(()=>editShelf(saved,{op:"watch",clip:{...clip,at:Infinity,duration:23}})).toThrow();
  });
});
