import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {accountService} from "../identity/accountService";
import * as transfer from "../identity/fileTransfer";
import {address,destination,packLetter,unpackLetter} from "./letter";
import {applyRules,canRespond,checkConfig,defaults,matchesFolder,matchesSearch,threads,type Editing} from "./organizer";
import {openMail,type Row} from "./mailbox";
import * as registry from "./networkNames";

const owner="1".repeat(64),device="2".repeat(64),issuer="3".repeat(64),peer="4".repeat(64);
const now=Date.now(),day=86400000;
const row:Row={subject:"Билет",text:"Экспедиция в июне",id:"5".repeat(64),issuer,device:peer,read:false,sent:false,
  expires:now+7*day,files:[{kind:"pdf",size:120}]};
const draft:Editing={address:address("fast",issuer,"plans"),subject:"Завтра",text:"На связи",
  key:"draft",updated:now,device:peer};
const via={reply:row.id,to:"",from:"",auto:false};
const config={...defaults(),vacation:{enabled:true,since:now-1,start:"",end:"",subject:"Нет на месте",text:"Вернусь"}};
const check=()=>{};
afterEach(()=>{vi.useRealTimers();vi.restoreAllMocks();});

describe("Адреса и конверты",()=>{
  it.each(["anon","fast"] as const)("общий суффикс, старый адрес только в собственном профиле %s",p=>{
    expect(address(p,issuer)).toBe(issuer+"@mail.alt");
    expect(destination(p,issuer+"@"+p+".alt")).toEqual({id:issuer,box:""});
    expect(destination(p,address(p,issuer,"team-1"))).toEqual({id:issuer,box:"team-1"});
    for(const bad of ["+"+issuer+"@mail.alt","private+"+issuer+"@fast.alt","a+b+"+issuer+"@mail.alt",issuer+"@mail.alt.org",
      "a@localhost",issuer+"@"+(p==="fast"?"anon":"fast")+".alt"])expect(()=>destination(p,bad)).toThrow();
  });
  it("читает v1 и v2, отвергает подмену адресных полей",async()=>{
    for(const v of [undefined,{...via,from:"studio",to:"desk"}]){
      const {data}=await packLetter("Тема","Содержание",[],check,v);
      expect((await unpackLetter(data,check)).letter.via).toEqual(v);
    }
    for(const v of [{...via,to:"box@external.org"},{...via,from:"xyz\n"},{...via,reply:"a"},{...via,extra:true}]){
      await expect(packLetter("Тема","Содержание",[],check,v)).rejects.toThrow();
    }
  });
  it("не объединяет совпадение темы, чужой контакт, устройство и ящик",()=>{
    const reply={...row,sent:true,id:"6".repeat(64),via};
    const other=[{...reply,id:"7".repeat(64),issuer:owner},{...reply,id:"8".repeat(64),device},
      {...reply,id:"9".repeat(64),via:{...via,from:"studio"}},{...row,id:"a".repeat(64)}];
    const group=threads([reply,...other,row]);
    expect(group(row)).toEqual([reply,row]);
    for(const r of other)expect(group(r)).toEqual([r]);
  });
  it("соблюдает все условия фильтра, исключает спам и корзину из общей выдачи",()=>{
    const c=defaults();
    c.tags=[{name:"Отпуск",key:"tag",color:"#654321"}];
    c.rules=[{sender:issuer,match:"июне",files:true,action:"important",label:"tag",key:"rule"}];
    checkConfig(c);
    expect(applyRules(row,c)).toMatchObject({labels:["tag"],important:true});
    expect(applyRules({...row,files:[]},c).important).toBeUndefined();
    for(const folder of ["trash","spam"] as const)expect(matchesFolder({...row,folder},"all",now)).toBe(false);
    expect(matchesFolder({...row,until:now+10},"inbox",now)).toBe(false);
    expect(matchesFolder({...row,until:now},"inbox",now)).toBe(true);
    expect(matchesSearch(row,"from:север subject:билет has:file is:unread","Север")).toBe(true);
    expect(matchesSearch(row,"to:север","Север")).toBe(false);
  });
  it("не отвечает на старые и автоматические письма, в спам и до истечения 4 дней",()=>{
    expect(canRespond(row,config,now-4*day,now)).toBe(true);
    expect(canRespond(row,config,now-4*day+1,now)).toBe(false);
    for(const r of [{...row,expires:row.expires-day},{...row,via:{...via,auto:true}},{...row,folder:"spam" as const},
      {...row,via:{...via,to:"unknown"}}])expect(canRespond(r,config,0,now)).toBe(false);
    expect(canRespond(row,{...config,blocked:[issuer]},0,now)).toBe(false);
  });
});

describe("Защищённая очередь почты",()=>{
  let raw:string|null,network:number;
  const controller=new AbortController();
  const open=()=>openMail("fast",owner,device,controller.signal,check,()=>network as 0|1);
  const transmit=vi.fn(async(subject:string,text:string)=>({id:"9".repeat(64),letter:{subject,text,files:[]}}));
  beforeEach(()=>{
    raw=null;network=1;transmit.mockClear();vi.useFakeTimers();vi.setSystemTime(now);
    vi.spyOn(accountService,"mailArchive").mockImplementation(async()=>({check,data:raw,save:async s=>{raw=s;}}));
    vi.spyOn(transfer,"helperDevices").mockReturnValue([{id:issuer,device:peer,label:"Север"}]);
    vi.spyOn(transfer,"fileTransfer").mockReturnValue({
      sendLetter:transmit,
      list:async(key:string)=>key==="outbox"?(transmit.mock.calls.length?[{id:"9".repeat(64),expires:row.expires}]:[]):key==="list"?[row]:[],
      readLetter:async()=>({letter:{subject:row.subject,text:row.text,files:[]}})
    } as unknown as ReturnType<typeof transfer.fileTransfer>);
  });
  it("не отправляет при совпадении имён, подмене ключа, отзыве или блокировке",async()=>{
    const person={id:issuer,name:"Маяк",revision:2},other={...person,id:"6".repeat(64)};
    const names=vi.spyOn(accountService,"mailOwners").mockReturnValue([person]);
    const api=await open(),d={...draft,address:"team+evgeniy@mail.alt",boundId:issuer};
    expect(api.lookup(d.address).pinned).toBe(false);
    await expect(api.send(d,[])).rejects.toThrow();
    await expect(api.pinAddress(d.address,other.id)).rejects.toThrow();
    await api.pinAddress(d.address,issuer);
    const active=await open();
    expect(active.lookup("evgeniy@mail.alt")).toMatchObject({pinned:true,id:issuer,box:""});
    for(const boundId of [undefined,other.id])await expect(active.send({...d,boundId},[])).rejects.toThrow();
    for(const claims of [[person,other],[other],[{...person,id:owner}],[]]){
      names.mockReturnValue(claims);
      await expect(active.send(d,[])).rejects.toThrow();
      await expect(active.pinAddress(d.address,other.id)).rejects.toThrow();
    }
    names.mockReturnValue([person]);
    await active.configure({...defaults(),blocked:[issuer]});
    await expect(active.send(d,[])).rejects.toThrow();
    await active.configure(defaults());
    vi.mocked(transfer.helperDevices).mockReturnValue([]);
    await expect(active.send(d,[])).rejects.toThrow();
    expect(transmit).not.toHaveBeenCalled();
  });
  it("останавливает немедленную и отложенную отправку на отозванную карточку до передачи конверта",async()=>{
    vi.spyOn(accountService,"mailOwners").mockReturnValue([{id:issuer,name:"Маяк",revision:2}]);
    const d={...draft,address:"team+evgeniy@mail.alt",boundId:issuer};
    vi.spyOn(registry,"loadNetwork").mockResolvedValue({period:60,root:owner,keys:[],
      records:[{owner:issuer,name:"evgeniy",votes:[]},{owner,name:"sender",votes:[]}]});
    const control=vi.fn().mockRejectedValue(new Error("Эта карточка заменена."));
    const create=registry.networkNames;
    vi.spyOn(registry,"networkNames").mockImplementation((...params)=>({...create(...params),control}));
    const api=await open();
    await api.pinAddress(d.address,issuer);
    await expect(api.send(d,[])).rejects.toThrow("заменена");
    expect(control).toHaveBeenCalledWith("evgeniy",issuer);
    await api.schedule(d,now+1000);
    vi.setSystemTime(now+2000);
    control.mockResolvedValueOnce(true);
    await expect(api.dispatch()).rejects.toThrow();
    expect(control).toHaveBeenLastCalledWith("sender",owner);
    expect(transmit).not.toHaveBeenCalled();
  });
  it("сверяет закрепление повторно в момент отправки по расписанию",async()=>{
    const person={id:issuer,name:"Маяк",revision:2};
    const names=vi.spyOn(accountService,"mailOwners").mockReturnValue([person]);
    const api=await open(),d={...draft,address:"team+evgeniy@mail.alt",boundId:issuer};
    await api.pinAddress(d.address,issuer);
    await api.schedule(d,now+1000);
    const active=await open();
    names.mockReturnValue([person,{...person,id:"6".repeat(64)}]);
    vi.setSystemTime(now+2000);
    await expect(active.dispatch()).rejects.toThrow();
    expect(transmit).not.toHaveBeenCalled();
    expect(active.snapshot().plans[0].state).toBe("uncertain");
  });
  it("поднимает одиночный старый черновик без потерь",async()=>{
    raw=JSON.stringify({v:1,owner,device,deleted:{},rows:[row],draft:{...draft,address:issuer+"@fast.alt"}});
    const api=await open();
    await api.saveDraft(draft);
    await api.change([row.id],{star:true,folder:"trash"});
    const again=await open();
    expect(again.snapshot().drafts.map(d=>d.address)).toEqual([draft.address,issuer+"@fast.alt"]);
    expect(again.snapshot().rows[0]).toMatchObject({star:true,folder:"trash"});
  });
  it("не забирает задания до срока и при запрете сети, после перезапуска отправляет ровно раз",async()=>{
    const api=await open();
    await api.saveDraft(draft);await api.schedule(draft,now+1000);
    expect(api.snapshot().drafts).toEqual([]);
    await api.dispatch();network=0;vi.setSystemTime(now+1500);
    const next=await open();await next.dispatch();expect(transmit).not.toHaveBeenCalled();
    network=1;
    await Promise.all([next.dispatch(),next.dispatch()]);
    expect(transmit).toHaveBeenCalledTimes(1);
    expect(next.snapshot().plans).toEqual([]);
    expect(next.snapshot().rows[0].sent).toBe(true);
  });
  it("не повторяет отправку с неизвестным результатом",async()=>{
    const api=await open();await api.schedule(draft,now+50);vi.setSystemTime(now+100);
    transmit.mockRejectedValueOnce(Error());
    await expect(api.dispatch()).rejects.toThrow(/Автоповтора/);
    const next=await open();await next.dispatch();expect(transmit).toHaveBeenCalledTimes(1);
    expect(next.snapshot().plans[0].state).toBe("uncertain");
    await next.unschedule(draft.key);
    expect(next.snapshot().drafts).toEqual([draft]);
  });
  it("восстанавливает прерванную передачу как неподтверждённую",async()=>{
    const api=await open();await api.schedule(draft,now+500);
    raw=JSON.stringify({...api.snapshot(),plans:[{at:now,draft,state:"sending"}]});
    const again=await open();await again.dispatch();
    expect(again.snapshot().plans[0].state).toBe("uncertain");
    expect(transmit).not.toHaveBeenCalled();
  });
  it("автоответ ставится только при первом получении и отзывается до передачи",async()=>{
    const api=await open();await api.configure(config);
    await api.poll(issuer,peer);await api.poll(issuer,peer);
    expect(api.snapshot().plans).toHaveLength(1);
    await api.configure(defaults());await api.dispatch();
    expect(transmit).not.toHaveBeenCalled();
    expect(api.snapshot().plans).toEqual([]);
  });
  it("автоматический ответ идёт на проверенное устройство с признаком защиты от цикла",async()=>{
    const api=await open();await api.configure(config);
    await api.poll(issuer,peer);await api.dispatch();
    expect(transmit).toHaveBeenCalledWith(config.vacation.subject,config.vacation.text,[],{...via,auto:true});
  });
  it("не передаёт внешнему адресу и заблокированному контакту",async()=>{
    const api=await open();await api.configure({...defaults(),blocked:[issuer]});
    await expect(api.send(draft,[])).rejects.toThrow();
    await expect(api.schedule({...draft,address:"user@example.org"},now+500)).rejects.toThrow();
    expect(transmit).not.toHaveBeenCalled();
  });
});
