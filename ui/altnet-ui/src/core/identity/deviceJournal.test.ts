import {describe,expect,it} from "vitest";
import {acceptJournal,editDeviceJournal,enableJournal,journalPage,journalView,pruneJournal} from "./deviceJournal";
import type {Space} from "./deviceSpace";

const a="1".repeat(64),b="2".repeat(64);
const film={title:"Море",source:a,cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"};
const second={...film,cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe"};
const name="На выходные";
function state(to:string){
  const s:Space={v:1,rev:1,epoch:"a".repeat(43),enabled:true,clock:0,login:1,records:{},peers:{}};
  s.peers[to]={epoch:"b".repeat(43),through:0,ack:0,login:1,read:0,want:true,rev:1};
  enableJournal(s,{});
  return s;
}
function exchange(x:Space,y:Space,from:string,to:string,budget=112000){
  const page=journalPage(x,to,"fast",budget)!;
  acceptJournal(y,y.peers[from],page,"fast",true);
  return page;
}
describe("Личная видеотека",()=>{
  it("требует согласия и не переносит текст, адреса, файлы и закладки сериалов",()=>{
    const x=state(b),y=state(a);
    editDeviceJournal(x,a,{op:"opinion",film,value:{stars:5,text:"Только здесь",spoiler:true}});
    expect(exchange(x,y,a,b).changes).toHaveLength(0);
    exchange(y,x,b,a);
    expect(journalPage(x,b,"anon",112000)).toBeUndefined();
    expect(journalPage(x,b,"fast",35)?.changes).toHaveLength(0);
    x.paused=[b];expect(journalPage(x,b,"fast",112000)?.changes).toHaveLength(0);delete x.paused;
    const page=exchange(x,y,a,b);
    expect(JSON.stringify(page)).not.toContain("Только здесь");
    expect(journalView(y,b).personalJournal?.reviews).toEqual([{...film,stars:5,text:"",spoiler:false}]);
    expect(journalView(y,b,()=>false).personalJournal?.reviews).toEqual([]);
    expect(()=>acceptJournal(y,y.peers[a],page,"anon",true)).toThrow();
    const forged=structuredClone(page);
    Object.assign(forged.changes[0],{text:"утечка"});
    expect(()=>acceptJournal(y,y.peers[a],forged,"fast",true)).toThrow();
    delete y.journalSync;pruneJournal(y,"fast");
    expect(y.peers[a].films).toBeUndefined();
  });
  it("объединяет добавления офлайн и не воскрешает удалённое старой страницей",()=>{
    const x=state(b),y=state(a);
    exchange(x,y,a,b);exchange(y,x,b,a);
    editDeviceJournal(x,a,{op:"collection",name,first:film});
    editDeviceJournal(y,b,{op:"collection",name,first:second});
    const old=exchange(x,y,a,b);
    exchange(y,x,b,a);
    expect(journalView(y,b).personalJournal).toEqual(journalView(x,a).personalJournal);
    expect(journalView(y,b).personalJournal?.collections[0].items).toHaveLength(2);
    editDeviceJournal(x,a,{op:"collect",name,film,add:false});
    exchange(x,y,a,b);
    acceptJournal(y,y.peers[a],old,"fast",true);
    expect(journalView(y,b).personalJournal?.collections[0].items).toEqual([second]);
    exchange(y,x,b,a);
    expect(exchange(x,y,a,b).changes).toEqual([]);
  });
  it("сохраняет собственное добавление после отключения списка другого устройства",()=>{
    const x=state(b),y=state(a);
    exchange(x,y,a,b);exchange(y,x,b,a);
    editDeviceJournal(x,a,{op:"collection",name,first:film});
    exchange(x,y,a,b);
    editDeviceJournal(y,b,{op:"collect",name,film:second,add:true});
    delete y.journalSync;pruneJournal(y,"fast");
    expect(journalView(y,b).personalJournal?.collections).toEqual([{name,items:[second]}]);
  });
  it("догружает длинные списки по квитанциям и пропускает старую ревизию согласия",()=>{
    const x=state(b),y=state(a);
    exchange(x,y,a,b);exchange(y,x,b,a);
    for(let i=0;i<48;i++)editDeviceJournal(x,a,{op:"collection",name:name+i,first:film});
    const page=journalPage(x,b,"fast",1000)!;
    acceptJournal(y,y.peers[a],page,"fast",false);
    expect(journalView(y,b).personalJournal?.collections).toHaveLength(0);
    let count=0;
    while(count<100&&exchange(x,y,a,b,1000).changes.length){
      exchange(y,x,b,a);count++;
    }
    expect(count).toBeGreaterThan(1);
    expect(journalView(y,b).personalJournal?.collections).toHaveLength(48);
  });
});
