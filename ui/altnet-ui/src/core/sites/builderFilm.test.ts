import {beforeEach, expect, it, vi} from "vitest";
import {adaptFromSiteBuilderDoc, exportSingleHtml} from "../../builder/exporter";
import {bindLibraryVideo} from "./builderFilm";
import {filmVolume, verifyFilmLink} from "./film";
import {createSitePackage,filmIndex,openSitePage} from "./ipfsSitePackage";

const batch=vi.hoisted(()=>vi.fn());
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({batch})}));
beforeEach(()=>batch.mockReset());

const part=await filmVolume(new Blob(["abc"]),0);
const track={size:3,duration:20,container:"webm" as const,height:360,parts:[part.cid],chunks:part.chunks};
const publish=(t=track)=>createSitePackage("Видео",[{path:"index.html",title:"Видео",html:'<video src="alt-film:0:"></video>'}],new Map([["index.html",[t]]]));
const movie=await publish();
const address="ipfs://"+movie.root;
const model=adaptFromSiteBuilderDoc({title:"Лента",blocks:[{type:"video",src:address,muted:true}]});
const html=await (await exportSingleHtml(model,{bundleAssets:true,restrictExternalMedia:true,deterministic:true})).text();

it("вставляет проверенный ролик в подстраницу без копирования видео или обращения к сети",async()=>{
  batch.mockResolvedValueOnce([movie.car.slice().buffer]);
  const page=await bindLibraryVideo(html,"fast");
  expect(batch).toHaveBeenCalledTimes(1);
  expect(batch).toHaveBeenCalledWith("altnet-ipfs-site-cache",[{op:"read",key:"profile:fast:"+movie.root}]);
  expect(page.html).toContain('<video src="alt-film:0:"');
  const site=await createSitePackage("Лента",[{path:"index.html",title:"Старт",html:"Старт"},{path:"play.html",title:"Ролик",html:page.html}],new Map([["play.html",page.tracks!]]));
  const result=await openSitePage(site.root,"play.html",async(select,media)=>{
    if (!media) return site.car;
    expect(select).toEqual(part.chunks.map(c=>c.toString()));
    await verifyFilmLink(new Uint8Array(media.proof),site.root,media.volume);
    return part.car();
  });
  const reader=result.loadMedia!.film!.file(0,()=>true);
  expect(new TextDecoder().decode(await reader.read(0,3))).toBe("abc");
  expect(result.pages[1].html).toContain("alt-media:0:");
});
it("не переходит в другой профиль и не запрашивает неизвестный адрес в сети",async()=>{
  batch.mockResolvedValueOnce([undefined]);
  await expect(bindLibraryVideo(html,"anon")).rejects.toThrow("этом профиле");
  expect(batch).toHaveBeenCalledTimes(1);
  await expect(bindLibraryVideo(html+html,"fast")).rejects.toThrow("разных страницах");
  await expect(bindLibraryVideo('<a href="'+address+'">Ссылка</a>',"fast")).resolves.not.toHaveProperty("tracks");
  expect(batch).toHaveBeenCalledTimes(1);
});
it("отклоняет чужой том при проверке индекса до закрепления",async()=>{
  const other=await filmVolume(new Blob(["xyz"]),0);
  const bad=await publish({...track,parts:[other.cid]});
  await expect(filmIndex(bad.car,bad.root)).rejects.toThrow("Повреждено");
});
