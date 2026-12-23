import {beforeEach,describe,expect,it,vi} from "vitest";
import {createSitePackage} from "./ipfsSitePackage";
import {importSiteCar} from "./importSiteCar";
import {cacheVerifiedSite} from "./ipfsSiteCache";

const batch=vi.hoisted(()=>vi.fn());
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({linuxSites:true,batch})}));
const onion="a".repeat(56)+".onion";
const site=await createSitePackage("Атлас",[{path:"index.html",title:"Станция",html:"<p>Карта</p>"}]);
const data=()=>Uint8Array.from(site.car).buffer;
const root=site.root;
beforeEach(()=>{batch.mockReset().mockResolvedValue([{bytes:site.car.byteLength,count:1,removed:0}]);});

describe("Импорт по адресу из карточки",()=>{
  it.each(["anon","fast"] as const)("сохраняет только в выбранный профиль %s",async profile=>{
    const file=new File([data()],"test.car");
    const parsed=await importSiteCar({source:"file",file},root,profile,new AbortController().signal);
    expect(parsed.root).toBe(root);
    expect(batch).toHaveBeenCalledTimes(1);
    expect(batch).toHaveBeenCalledWith("altnet-ipfs-site-cache",[{op:"put",key:"profile:"+profile+":"+root,value:data()}]);
  });
  it("Tor и Yggdrasil не переключаются друг на друга, адрес из интернета не принимается",async()=>{
    const signal=new AbortController().signal;
    await expect(importSiteCar({source:"contacts"},root,"fast",signal)).rejects.toThrow();
    await expect(importSiteCar({source:"onion",onion},root,"fast",signal)).rejects.toThrow();
    await expect(importSiteCar({source:"mesh"},root,"anon",signal)).rejects.toThrow();
    await expect(importSiteCar({source:"onion",onion:"https://example.test"},root,"anon",signal)).rejects.toThrow();
    expect(batch).not.toHaveBeenCalled();
  });
  it.each(["anon","fast"] as const)("передаёт в клиент только параметры маршрута %s и проверяет ответ",async profile=>{
    batch.mockResolvedValueOnce([data()]);
    const source=profile==="anon"?{source:"onion" as const,onion}:{source:"mesh" as const};
    await importSiteCar(source,root,profile,new AbortController().signal);
    expect(batch.mock.calls[0]).toEqual(["site-transport",[{cid:root,profile,...(profile==="anon"?{onion}:{})}]]);
    expect(batch.mock.calls[1]).toEqual(["altnet-ipfs-site-cache",[{op:"preview",key:"profile:"+profile+":"+root,value:data()}]]);
    batch.mockReset().mockResolvedValueOnce([new Uint8Array([0,2,7]).buffer]);
    await expect(importSiteCar(source,root,profile,new AbortController().signal)).rejects.toThrow();
    expect(batch).toHaveBeenCalledTimes(1);
  });
  it("ищет в карточках без onion, сохраняет только проверенный CID в анонимном профиле",async()=>{
    const signal=new AbortController().signal;
    batch.mockResolvedValueOnce([data()]);
    await importSiteCar({source:"contacts"},root,"anon",signal);
    expect(batch.mock.calls[0]).toEqual(["site-transport",[{cid:root,profile:"anon"}]]);
    expect(batch.mock.calls[1][1][0].key).toBe("profile:anon:"+root);
    const wrong=await createSitePackage("Другой",[{path:"index.html",title:"Другой",html:"<p>А</p>"}]);
    batch.mockReset().mockResolvedValueOnce([Uint8Array.from(wrong.car).buffer]);
    await expect(importSiteCar({source:"contacts"},root,"anon",signal)).rejects.toThrow();
    expect(batch).toHaveBeenCalledTimes(1);
  });
  it("Windows запрашивает CID только в быстром профиле и отбрасывает подмену до записи",async()=>{
    const windowsMesh=vi.fn().mockResolvedValue(data());
    vi.stubGlobal("window",{location:{protocol:"resource:"},altNetSecurity:{windowsMesh}});
    try{
      const signal=new AbortController().signal;
      await expect(importSiteCar({source:"mesh"},root,"anon",signal)).rejects.toThrow();
      expect(windowsMesh).not.toHaveBeenCalled();
      const pending=importSiteCar({source:"mesh"},root,"fast",signal);
      expect(windowsMesh).toHaveBeenCalledWith("meshCar",root);
      await pending;
      expect(batch).toHaveBeenCalledWith("altnet-ipfs-site-cache",[{op:"preview",key:"profile:fast:"+root,value:data()}]);
      batch.mockClear();
      windowsMesh.mockResolvedValueOnce(new Uint8Array([0,2,7]).buffer);
      await expect(importSiteCar({source:"mesh"},root,"fast",signal)).rejects.toThrow();
      windowsMesh.mockRejectedValueOnce(Error("offline"));
      await expect(importSiteCar({source:"mesh"},root,"fast",signal)).rejects.toThrow("offline");
      expect(batch).not.toHaveBeenCalled();
    } finally {vi.unstubAllGlobals();}
  });
  it("отмена во время получения и проверки не запускает запись",async()=>{
    const transport=new AbortController();
    batch.mockImplementationOnce(()=>{transport.abort();return [data()];});
    await expect(importSiteCar({source:"mesh"},root,"fast",transport.signal)).rejects.toMatchObject({name:"AbortError"});
    expect(batch).toHaveBeenCalledTimes(1);
    const check=new AbortController();
    const pending=cacheVerifiedSite(site.car,root,"anon",check.signal);
    check.abort();
    await expect(pending).rejects.toMatchObject({name:"AbortError"});
    expect(batch).toHaveBeenCalledTimes(1);
  });
});
