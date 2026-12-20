import {afterEach,describe,expect,it,vi} from "vitest";
import {accountService} from "../identity/accountService";
import * as transfers from "../identity/fileTransfer";
import type {MailBook} from "./mailbox";
import {mailDelivery,checkMailRoutes,routeTag,routeUsage,unwrapParcel,wrapParcel,type MailRoute} from "./routeDelivery";
import {checkConfig,defaults} from "./organizer";

const id="a".repeat(64),device="b".repeat(64),back={id,device};
const item={id,header:"q".repeat(128),bytes:new Uint8Array(45).fill(5).buffer};

afterEach(()=>vi.restoreAllMocks());

function setup(){
  const target={id:"c".repeat(64),device:"d".repeat(64)};
  const spare={id:"e".repeat(64),device:"f".repeat(64)};
  const self={id:"0".repeat(64),device:"1".repeat(64)};
  const readers=[back,target,spare];
  const contacts=readers.map(p=>({id:p.id,devices:[{id:p.device,revoked:false}]}));
  const reputation=readers.map(p=>({kind:"person",id:p.id,mark:"trusted"}));
  vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{anon:{contacts}},reputation:{anon:reputation}} as unknown as ReturnType<typeof accountService.getSnapshot>);
  const at=Date.now();
  const clock=vi.spyOn(Date,"now").mockReturnValue(at);
  const bytes=wrapParcel(item);
  const route:MailRoute={id,src:id,dst:device,hop:1,to:target,until:at+86400000,size:bytes.length,
    attempts:[{peer:back,outer:device,at}]};
  const book={rows:[],deleted:{},settings:{...defaults(),chainMail:true},searches:[],routes:[route]} as unknown as MailBook;
  const posts:string[]=[];
  vi.spyOn(transfers,"fileTransfer").mockImplementation((_,peer,_device,_signal,scope)=>({
    list:async()=>scope==="mail"?[{id}]:[],
    sealedLetter:async()=>item,
    postRoute:async(data:Uint8Array,caption:string,verify:()=>void)=>{
      verify();
      expect(data).toEqual(bytes);
      expect(caption).toContain("r1:d:"+id+":");
      posts.push(peer);
      return "2".repeat(64);
    }
  } as unknown as ReturnType<typeof transfers.fileTransfer>));
  let paused=false;
  const client=mailDelivery({profile:"anon",self,signal:new AbortController().signal,check:()=>{},slots:()=>paused?0:1,
    snapshot:()=>book,update:async edit=>{Object.assign(book,edit(book));},append:async()=>{throw Error();}});
  return {book,posts,client,spare,contacts,at,clock,route,pause:()=>{paused=true;}};
}

describe("Доставка писем через доверенных участников",()=>{
  it("при молчащем соседе дожидается срока квитанции и переключается только один раз",async()=>{
    const {book,posts,client,spare,at,clock}=setup();
    clock.mockReturnValue(at+179999);
    await client.poll(back,true,[]);
    expect(posts).toHaveLength(0);
    clock.mockReturnValue(at+180000);
    await Promise.all([client.poll(back,true,[]),client.poll(back,true,[])]);
    expect(posts).toEqual([spare.id]);
    expect(book.routes[0].attempts).toHaveLength(2);
  });
  it("не отправляет резервную копию после подтверждения, блокировки или отзыва устройства",async()=>{
    const {posts,client,book,contacts,route,pause}=setup();
    route.confirmed=true;
    await client.poll(back,false,[]);
    route.confirmed=false;
    book.settings.blocked=[contacts[2].id];
    await client.poll(back,false,[]);
    book.settings.blocked=[];
    contacts[2].devices[0].revoked=true;
    await client.poll(back,false,[]);
    contacts[2].devices[0].revoked=false;
    pause();
    await client.poll(back,false,[]);
    expect(posts).toHaveLength(0);
  });
  it("не включает пересылку автоматически и ограничивает размер очереди",()=>{
    const cfg=defaults();
    expect([cfg.chainMail,cfg.forwardMail]).toEqual([false,false]);
    for(const mailQuota of [0,1,1e9,NaN])expect(()=>checkConfig({...cfg,mailQuota})).toThrow();
    const copy={peer:back,outer:id,at:Date.now()};
    const job:MailRoute={id,src:id,dst:device,hop:2,back,until:Date.now()+60000,size:1048576,attempts:[copy]};
    checkMailRoutes([job]);
    expect(routeUsage([job])).toBeGreaterThan(job.size);
    expect(routeUsage([{...job,attempts:[copy,copy]}])).toBeGreaterThan(2*job.size);
    expect(routeUsage([{...job,until:0}])).toBe(0);
    for(const bad of [{hop:0},{hop:6},{size:-1},{to:back},{attempts:Array(4).fill(copy)}])
      expect(()=>checkMailRoutes([{...job,...bad}])).toThrow();
    expect(()=>checkMailRoutes(Array(49).fill(job))).toThrow();
  });
  it("не переносит метки между профилями, устройствами и письмами",async()=>{
    const tag=await routeTag("anon",id,back);
    expect(await routeTag("fast",id,back)).not.toBe(tag);
    expect(await routeTag("anon",device,back)).not.toBe(tag);
    expect(await routeTag("anon",id,{id,device:id})).not.toBe(tag);
  });
  it("передаёт неизменный внутренний конверт и проверяет границы полей",()=>{
    const data=wrapParcel(item);
    expect(unwrapParcel(data)).toEqual(item);
    expect(()=>unwrapParcel(data.slice(0,-40))).toThrow();
    data[68]=0;
    expect(()=>unwrapParcel(data)).toThrow();
    new DataView(data.buffer).setUint32(0,4294967295);
    expect(()=>unwrapParcel(data)).toThrow();
    expect(()=>wrapParcel({...item,id:"invalid"})).toThrow();
  });
});
