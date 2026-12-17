import {describe,it,expect,vi} from "vitest";
import {sha256} from "multiformats/hashes/sha2";
import {createSitePackage,publicationBytes,verifySitePackage} from "../sites/ipfsSitePackage";
import {prepareCarUpload} from "../sites/ipfsSiteCache";
import {cleanPublicationMarkup} from "./publication";
import {readAnimation} from "../../screens/SiteBuilder/lottie";

const page={path:"index.html",title:"Test",html:"<p>Test</p>"};
describe("защита публикации",()=>{
  it.each([
    "data:image/svg+xml;base64,PHN2Zz4=","data:image/png;base64,UElD","data:image/jpeg;base64,AAA!",
    "data:application/pdf;base64,UElD","data:video/mp4;base64,AAAA","data:audio/ogg;base64,AAAA",
    "d&#97;ta:image/jpeg;base64,UElD","data:image/png;base64,AA==&#65;","da\nta:image/png;base64,AA==",
    "data:i&#109;age/png;base64,AAAA","data:image/png;base64,AAA%3d","data:text/html;base64,AAAA",
    "data:image/svg+xml;utf8,anything","data:;base64,AAAA","data: image/png;base64,AAAA"
  ])("не создаёт ни одного блока при ошибке на второй странице %s",async url=>{
    const digest=vi.spyOn(sha256,"digest");
    try{
      await expect(createSitePackage("Test",[page,{...page,path:"z.html",html:'<img src="'+url+'">'}])).rejects.toThrow();
      expect(digest).not.toHaveBeenCalled();
    }finally{digest.mockRestore();}
  });
  it("оставляет текст и CSP, убирает встроенные служебные поля",async()=>{
    const html='<meta http-equiv="Content-Security-Policy" content="img-src data:;">'+page.html;
    const site=await createSitePackage("Test",[{...page,html:'<!--private--><meta name="author" content="private">'+html}]);
    expect((await verifySitePackage(site.car,site.root)).pages[0].html).toBe(html);
    const fresh=await prepareCarUpload(new Uint8Array(site.car).buffer,site.root);
    expect(fresh.root).toBe(site.root);
    await expect(prepareCarUpload(fresh.car.slice().buffer,site.root.slice(0,-2)+"aa")).rejects.toThrow();
  });
  it("закрывает путь в отправку при подмене байтов или CID",async()=>{
    const {root,car}=await createSitePackage("Test",[page]);
    expect(await publicationBytes(root,car)).toEqual(car.slice().buffer);
    await expect(publicationBytes(root,car.slice())).rejects.toThrow();
    await expect(publicationBytes("other",car)).rejects.toThrow();
    car[12]^=1;
    await expect(publicationBytes(root,car)).rejects.toThrow();
  });
  it("не раздаёт сторонний код из старого архива",async()=>{
    const {root,car}=await createSitePackage("Test",[{...page,html:"<script>private()</script>"}]);
    await expect(prepareCarUpload(new Uint8Array(car).buffer,root)).rejects.toThrow();
  });
  it("проверяет даже фон и постер",async()=>{
    await expect(cleanPublicationMarkup("url(data:image/gif;base64,AAAA)")).rejects.toThrow();
    await expect(cleanPublicationMarkup('<video poster="data:image/gif;base64,AAAA">')).rejects.toThrow();
  });
  it("удаляет из анимации служебную информацию и имена слоёв",()=>{
    const source={w:300,h:200,fr:24,ip:0,op:10,meta:{author:"private"},layers:[{ty:4,nm:"private",mn:"private",shapes:[]}]};
    expect(readAnimation(JSON.stringify(source))).toEqual({w:300,h:200,fr:24,ip:0,op:10,layers:[{ty:4,shapes:[]}]});
  });
});
