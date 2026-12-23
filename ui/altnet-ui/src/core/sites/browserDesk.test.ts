import {describe,expect,it} from "vitest";
import {parseBrowserAddress} from "./browserNavigation";
import {editBookmark,readBookmarks,toggleBookmark,bookmarksKey} from "./browserBookmarks";
import {wantsTranslation} from "./localTranslation";
import {savedRoots} from "./ipfsSiteCache";

const root="bafyreigtyjaoj5k2suhsp5ntybwqu6m7ljsn2dawfsvnctymnj4p3muv3i";
describe("Браузер и профиль",()=>{
  it("узнаёт адрес без схемы и ссылки IPLD без обращения к сети",()=>{
    expect(parseBrowserAddress(root).url).toBe("ipfs://"+root);
    expect(parseBrowserAddress("ipld://"+root+"/hello.html#map").url).toBe("ipfs://"+root+"/hello.html#map");
    for(const input of ["ipld://bad","ipld://"+root+"/../escape","ipld://"+root+"?url=http://external.test"])expect(()=>parseBrowserAddress(input)).toThrow();
  });
  it("не изменяет соседний профиль и чужую новую редакцию закладки",()=>{
    const entries=new Map<string,string>();
    const storage={getItem:(k:string)=>entries.get(k)??null,setItem:(k:string,v:string)=>entries.set(k,v)};
    const [item]=toggleBookmark(storage,"ipfs://"+root,"Станция",1,"anon");
    editBookmark(storage,"anon",item,"Гид","Север");
    expect(readBookmarks(storage,"fast")).toEqual([]);
    const value=entries.get(bookmarksKey("anon"));
    expect(()=>editBookmark(storage,"anon",item,"Другое","")).toThrow();
    expect(entries.get(bookmarksKey("anon"))).toBe(value);
    const [current]=readBookmarks(storage,"anon");
    expect(current).toEqual({...item,title:"Гид",folder:"Север"});
    expect(()=>editBookmark(storage,"anon",current,"Гид","С".repeat(49))).toThrow();
    expect(editBookmark(storage,"anon",current,"Без папки","")[0].folder).toBeUndefined();
  });
  it("отвергает повреждённые папки и неизвестный профиль",async()=>{
    expect(()=>readBookmarks({getItem:()=>JSON.stringify([{title:"X",url:"alt://site/a",createdAt:1,folder:123}])},"fast")).toThrow();
    await expect(savedRoots("public" as never)).rejects.toThrow();
  });
  it("оставляет служебные адреса, уже переведённый текст и номера без изменений",()=>{
    expect(wantsTranslation("Hello, AltNet!","ru")).toBe(true);
    expect(wantsTranslation("Северное сияние","en")).toBe(true);
    for(const s of ["500","Северное сияние","ipfs://"+root,root,"https://sample.invalid","alice@mail.alt"])
      expect(wantsTranslation(s,"ru")).toBe(false);
  });
});
