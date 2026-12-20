import {afterEach,describe,expect,it,vi} from "vitest";
import {digest,keypair,sign,fingerprint,readUnverified,verify,lockOf,open,seal} from "../identity/accountCrypto";
import {createAccount,unlockAccount,lockAccount,claimNetworkName,recoverAccount,exportBackup} from "../identity/account";
import * as native from "../nativeWorkspaceRecords";
import {inspectProof,inspectRoot,loadNetwork,packNetwork,networkNames} from "./networkNames";
import {registryGuard} from "./nameRegistry";
import type {MailBook} from "./mailbox";

async function setup(){
  const keys=await Promise.all(Array.from({length:6},()=>keypair()));
  const pub=keys.map(k=>k.x).sort();
  const root=await digest(JSON.stringify(["altnet-global-names-v2",pub]));
  const net={root,keys:pub};
  const owner="1".repeat(64),name="evgeniy",mark=await digest("altnet-mail-name-v2/"+name);
  const issue=(i:number,patch:Record<string,unknown>={})=>sign("altnet-name-witness-v2+jws",
    {net:root,witness:keys[i].x,name:mark,owner,until:0,seq:1,...patch},keys[i]);
  const votes=await Promise.all([0,1,2,3].map(i=>issue(i)));
  return {net,owner,name,issue,votes};
}

afterEach(()=>vi.restoreAllMocks());

describe("Общий реестр сети",()=>{
  it("проверяет два снимка от исходной восьмёрки, хранит старые имена и запрещает откат",async()=>{
    const signers=await Promise.all(Array.from({length:33},()=>keypair()));
    const period=60;
    let keys=signers.slice(0,8).map(k=>k.x).sort();
    const root=await digest(JSON.stringify(["altnet-global-names-v3",period,keys]));
    const net=await inspectRoot({keys,period,root});
    const owner="1".repeat(64),name="evgeniy",mark=await digest("altnet-mail-name-v2/"+name);
    const votes=await Promise.all(keys.slice(0,5).map(witness=>sign("altnet-name-witness-v3+jws",
      {net:root,witness,name:mark,owner,until:0,seq:1,epoch:7},signers.find(k=>k.x===witness)!)));
    type Book=NonNullable<MailBook["network"]>;
    let base=root,head=root,trail:NonNullable<Book["trail"]>=[];
    const checkpoints:NonNullable<Book["checkpoints"]>=[];
    for(let i=1;i<=25;i++){
      const old=keys[7],key=signers[i+7].x,snapshot=await digest("bindings"+i);
      const row={key,tls:"AA",host:"200::"+i,port:17920+i,onion:"a".repeat(55)+String.fromCharCode(96+i)+".onion"};
      const pin=await digest(JSON.stringify(Object.values(row)));
      const change=await digest(JSON.stringify(["altnet-name-handover-v1",head,old,key,pin,snapshot]));
      const signatures=await Promise.all(keys.slice(0,5).map(witness=>sign("altnet-name-handover-v1+jws",
        {change,witness},signers.find(k=>k.x===witness)!)));
      trail.push({old,key,pin,row,snapshot,signatures});
      keys=[...keys.slice(0,7),key].sort();
      head=change;
      if(i%12===0){
        checkpoints.push({height:i,base,head,keys,snapshot,proof:trail});
        base=head;
        trail=[];
      }
    }
    const batch=vi.fn(async()=>[net] as unknown[]);
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch});
    const saved={...net,checkpoints,trail,records:[{name,owner,votes}]};
    const loaded=await loadNetwork("anon",saved);
    expect(loaded?.records[0].owner).toBe(owner);
    expect(loaded?.checkpoints).toHaveLength(2);
    const packed=await packNetwork(saved);
    expect(JSON.stringify(packed).length).toBeLessThan(JSON.stringify(saved).length/2);
    expect(await loadNetwork("anon",JSON.parse(JSON.stringify(packed)))).toEqual(loaded);
    const block=packed.pages[0];
    for(const bad of [{height:24},{root:head},{count:0},{pages:[packed.pages[1],block]},
      {pages:[{...block,size:1}]},{pages:[{...block,size:65537}]},
      {pages:[{...block,data:block.data.slice(0,-8)}]},{tail:null},{records:[]}]){
      await expect(loadNetwork("anon",{...packed,...bad})).rejects.toThrow();
    }
    const forged=await packNetwork({...saved,records:[{name,owner:head,votes}]});
    await expect(loadNetwork("anon",forged)).rejects.toThrow();
    const first=checkpoints[0],last=checkpoints[1];
    for(const bad of [[last],[first,first],[first,{...last,keys:net.keys}],
      [first,{...last,snapshot:root}],[{...first,head:root},last],[first,{...last,height:12}]]){
      await expect(loadNetwork("anon",{...saved,checkpoints:bad})).rejects.toThrow();
    }
    let book={network:loaded,pins:[]} as unknown as MailBook;
    const api=networkNames("anon",owner,()=>{},()=>book,async edit=>{book=edit(book);});
    batch.mockResolvedValueOnce([{state:"confirmed",votes,reached:1,reserves:0,trail:[],checkpoints:[first]}]);
    await expect(api.request(name,false)).rejects.toThrow("отстал");
    expect(book.network).toBe(loaded);
    batch.mockResolvedValueOnce([{state:"confirmed",votes,reached:1,reserves:0,trail,checkpoints}]);
    expect(await api.request(name,false)).toBe(owner);
    expect(batch).toHaveBeenLastCalledWith("name-registry",[{op:"registry",key:"anon",
      value:{root,name,ticket:null,trail,checkpoints}}]);
    // В новой сборке обе страницы доступны локально, в ящике нужен только хвост.
    const origin={height:24,head:last.head};
    batch.mockResolvedValue([{...net,checkpoints}]);
    const upgraded=await loadNetwork("anon",packed);
    expect(upgraded?.origin).toEqual(origin);
    const delta=await packNetwork(upgraded!);
    expect(delta.pages).toEqual([]);
    expect(delta.format).toBe("registry-deflate-2");
    expect(delta.height).toBe(25);
    expect(await loadNetwork("anon",delta)).toEqual(upgraded);
    const clean=await loadNetwork("anon");
    expect(clean?.origin).toEqual(origin);
    expect(clean?.records).toEqual([]);
    for(const bad of [{height:12,head:last.head},{height:24,head:first.head},{height:0,head:root}]){
      await expect(loadNetwork("anon",{...delta,origin:bad})).rejects.toThrow();
    }
    batch.mockResolvedValueOnce([{...net,checkpoints:[first]}]);
    await expect(loadNetwork("anon",delta)).rejects.toThrow();
    batch.mockResolvedValueOnce([{...net,checkpoints:[first,{...last,head:root}]}]);
    await expect(loadNetwork("anon",delta)).rejects.toThrow();
    book={...book,network:upgraded};
    batch.mockResolvedValueOnce([{state:"confirmed",votes,reached:1,reserves:0,trail,origin}]);
    expect(await api.request(name,false)).toBe(owner);
    expect(batch).toHaveBeenLastCalledWith("name-registry",[{op:"registry",key:"anon",
      value:{root,name,ticket:null,trail,checkpoints:[],origin}}]);
    batch.mockResolvedValueOnce([{state:"confirmed",votes,reached:1,reserves:0,trail,origin:{...origin,head:root}}]);
    await expect(api.request(name,false)).rejects.toThrow();
    batch.mockResolvedValueOnce([{state:"confirmed",votes,reached:1,reserves:0,trail:[],origin}]);
    await expect(api.request(name,false)).rejects.toThrow("отстал");
  });
  it("хранит все группы свидетельств и отклоняет пропуск, повтор или подмену блока",async()=>{
    const {net,issue}=await setup();
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch:async()=>[net]});
    const records=await Promise.all(Array.from({length:13},async(_,i)=>{
      const name="mail"+i,owner=await digest("owner"+i),mark=await digest("altnet-mail-name-v2/"+name);
      const votes=await Promise.all([0,1,2,3].map(k=>issue(k,{name:mark,owner,seq:i+1})));
      return {name,owner,votes};
    }));
    const saved={...net,records};
    const packed=await packNetwork(saved);
    expect(await loadNetwork("fast",packed)).toEqual(saved);
    const [a,b,c]=packed.receipts;
    expect(packed.receipts.length).toBe(3);
    for(const receipts of [[a,b],[a,a,c],[a,c,b],[a,b,{...c,data:c.data.slice(2)}]]){
      await expect(loadNetwork("fast",{...packed,receipts})).rejects.toThrow();
    }
  });
  it("автодопуск подтверждает ключ профиля, включая перезапуск и восстановление",async()=>{
    const options={name:"Мира",callsign:"Астра",deviceName:"Станция",password:"длинный пароль 1234"};
    const made=await createAccount(options);
    const unlocked=await unlockAccount(made.vault,options.password);
    const restored=await recoverAccount({...options,backup:made.backup,recoveryCode:made.recoveryCode});
    for(const session of [made.session,unlocked,restored.session]){
      for(const p of ["fast","anon"] as const){
        const token=await claimNetworkName(session,p,"1".repeat(64),"arctic",true);
        expect(token.length).toBeLessThan(1600);
        const t=readUnverified(token) as {authority:string;device:string;owner:string};
        expect(await verify("altnet-name-request-v3+jws",token,t.device)).toEqual(t);
        const cert=readUnverified(t.authority) as {root:string;device:string};
        expect(await verify("altnet-name-authority-v3+jws",t.authority,cert.root)).toEqual({root:cert.root,device:t.device});
        expect(await fingerprint(cert.root)).toBe(t.owner);
        expect(t.owner).toBe(session.personas[p].id);
        expect(await fingerprint(t.device)).toBe(session.deviceIds[p]);
        expect(Object.keys(t).sort()).toEqual(["authority","device","name","net","owner","until"]);
      }
      lockAccount(session);
      await expect(claimNetworkName(session,"fast","1".repeat(64),"arctic",true)).rejects.toThrow();
    }
  });
  it("выдаёт допуск старому профилю только после локальной проверки кода при резервном копировании",async()=>{
    const password="пароль проверки старого профиля";
    const made=await createAccount({name:"Мира",callsign:"Астра",deviceName:"Станция",password});
    const typ="altnet-account-v1+jwe";
    const lock=await lockOf(typ,made.vault,password);
    const local=JSON.parse(await open(typ,made.vault,lock.key,true));
    delete local.nameAuthority;
    lockAccount(made.session);
    const vault=await seal(typ,JSON.stringify(local),lock.key,lock.salt);
    const old=await unlockAccount(vault,password);
    const claim=()=>claimNetworkName(old,"anon","1".repeat(64),"arctic",true);
    try{
      await expect(claim()).rejects.toThrow("резервную копию");
      await expect(exportBackup(old,"неверный код")).rejects.toThrow();
      await expect(claim()).rejects.toThrow("резервную копию");
      await exportBackup(old,made.recoveryCode);
      const token=await claim();
      expect((readUnverified(token) as {owner:string}).owner).toBe(old.personas.anon.id);
    }finally{lockAccount(old);}
  });
  it("проверяет переход от восьми исходных ключей, исключает подмену и смешение подписей",async()=>{
    const signers=await Promise.all(Array.from({length:9},()=>keypair()));
    const keys=signers.slice(0,8).map(k=>k.x).sort(),period=60;
    const root=await digest(JSON.stringify(["altnet-global-names-v3",period,keys]));
    const net=await inspectRoot({keys,period,root});
    const old=keys[7],key=signers[8].x,pin="a".repeat(64),snapshot="c".repeat(64);
    const change=await digest(JSON.stringify(["altnet-name-handover-v1",root,old,key,pin,snapshot]));
    const signatures=await Promise.all(keys.slice(0,5).map(witness=>sign("altnet-name-handover-v1+jws",
      {change,witness},signers.find(k=>k.x===witness)!)));
    const step={old,key,pin,snapshot,signatures};
    const name="orbit",owner="b".repeat(64),mark=await digest("altnet-mail-name-v2/"+name);
    const next=[...keys.slice(0,7),key].sort();
    const epoch=next.findIndex(k=>k!==key);
    const vote=(witness:string,view:string)=>sign("altnet-name-witness-v3+jws",
      {net:view,witness,name:mark,owner,until:0,seq:1,epoch},signers.find(k=>k.x===witness)!);
    const votes=await Promise.all([key,...next.filter(k=>k!==key&&k!==next[epoch]).slice(0,4)].map(k=>vote(k,change)));
    const proof=await inspectProof(net,name,votes,[step]);
    expect(proof.owner).toBe(owner);
    for(const trail of [[],[step,step],[{...step,pin:owner}],[{...step,snapshot:pin}],
      [{...step,signatures:Array(5).fill(signatures[0])}],[{...step,signatures:signatures.slice(1)}]]){
      await expect(inspectProof(net,name,votes,trail)).rejects.toThrow();
    }
    await expect(inspectProof(net,name,[await vote(old,change),...votes.slice(1)],[step])).rejects.toThrow();
    await expect(inspectProof(net,name,[await vote(key,change),await vote(keys[3],root),...votes.slice(2)],[step])).rejects.toThrow();
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch:async()=>[net]});
    const book={...net,trail:[step],records:[proof]};
    expect((await loadNetwork("anon",book))?.records).toEqual([proof]);
    await expect(loadNetwork("fast",{...book,trail:[]})).rejects.toThrow();
  });
  it("сохраняет подтверждённые маршруты даже при пустом поиске и восстанавливает их после входа",async()=>{
    const signers=await Promise.all(Array.from({length:9},()=>keypair()));
    const keys=signers.slice(0,8).map(k=>k.x).sort(),period=60;
    const root=await digest(JSON.stringify(["altnet-global-names-v3",period,keys]));
    const net=await inspectRoot({keys,period,root});
    const old=keys[7],key=signers[8].x,snapshot="c".repeat(64);
    const row={key,tls:"AA",host:"200::11",port:17920,onion:"a".repeat(56)+".onion"};
    const pin=await digest(JSON.stringify(Object.values(row)));
    const change=await digest(JSON.stringify(["altnet-name-handover-v1",root,old,key,pin,snapshot]));
    const signatures=await Promise.all(keys.slice(0,5).map(witness=>sign("altnet-name-handover-v1+jws",
      {change,witness},signers.find(k=>k.x===witness)!)));
    const trail=[{old,key,pin,snapshot,signatures,row}];
    const pending={state:"pending",reached:5,reserves:0,votes:[],trail};
    const batch=vi.fn(async()=>[pending] as unknown[]);
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch});
    let book={network:{...net,records:[]},pins:[]} as unknown as MailBook;
    const api=networkNames("fast","1".repeat(64),()=>{},()=>book,async edit=>{book=edit(book);});
    await expect(api.request("orion",false)).rejects.toThrow("Подписей пока недостаточно");
    expect(book.network?.trail).toEqual(trail);
    batch.mockResolvedValueOnce([net]);
    const opened=await loadNetwork("fast",book.network);
    expect(opened?.trail).toEqual(trail);
    await expect(api.request("other",false)).rejects.toThrow();
    expect(batch).toHaveBeenLastCalledWith("name-registry",[{op:"registry",key:"fast",value:{
      root,name:"other",ticket:null,trail}}]);
    batch.mockResolvedValueOnce([net]);
    await expect(loadNetwork("fast",{...net,records:[],trail:[{...trail[0],row:{...row,port:17921}}]})).rejects.toThrow();
    batch.mockResolvedValueOnce([{...pending,trail:[]}]);
    await expect(api.request("orion",false)).rejects.toThrow("отстал");
    expect(book.network?.trail).toEqual(trail);
  });
  it("после смены допускает старые решения, но не голос отдыхающего участника",async()=>{
    const signers=await Promise.all(Array.from({length:8},()=>keypair()));
    const keys=signers.map(k=>k.x).sort(),period=86400;
    const root=await digest(JSON.stringify(["altnet-global-names-v3",period,keys]));
    const net=await inspectRoot({keys,period,root});
    await expect(inspectRoot({...net,period:60})).rejects.toThrow();
    const name="arctic",mark=await digest("altnet-mail-name-v2/"+name);
    const vote=(index:number,epoch:number)=>sign("altnet-name-witness-v3+jws",{
      net:root,witness:keys[index],epoch,owner:"1".repeat(64),name:mark,until:0,seq:1
    },signers.find(k=>k.x===keys[index])!);
    const votes=await Promise.all([1,2,3,4,5].map(i=>vote(i,8)));
    const proof=await inspectProof(net,name,votes);
    await expect(inspectProof(net,name,votes.slice(0,4))).rejects.toThrow();
    await expect(inspectProof(net,name,[await vote(0,8),...votes.slice(1)])).rejects.toThrow();
    const api=vi.spyOn(native,"workspaceRecords");
    api.mockReturnValue({globalNames:true,batch:async()=>[net]});
    expect((await loadNetwork("anon",{...net,records:[proof]}))?.records[0]).toEqual(proof);
  });
  it("доверяет только составу установленного клиента и перепроверяет подписи после открытия",async()=>{
    const {net,owner,name,votes}=await setup();
    const api=vi.spyOn(native,"workspaceRecords");
    const book={...net,records:[{name,owner:"2".repeat(64),votes}]};
    api.mockReturnValue({globalNames:true,batch:async()=>[net]});
    for(const profile of ["anon","fast"] as const){
      const checked=await loadNetwork(profile,book);
      expect(registryGuard(checked,name)).toBe(owner);
      expect(()=>registryGuard(checked,name,"2".repeat(64))).toThrow();
    }
    await expect(loadNetwork("fast",{...book,root:"0".repeat(64)})).rejects.toThrow();
    api.mockReturnValue({globalNames:true,batch:async()=>[null]});
    await expect(loadNetwork("anon",book)).rejects.toThrow();
    await expect(inspectRoot({...net,keys:[...net.keys.slice(1),net.keys[2]]})).rejects.toThrow();
  });
  it("принимает любой из 15 составов большинства, отклоняет повтор, подмену и временный голос",async()=>{
    const {net,name,votes,issue,owner}=await setup();
    const all=[...votes,await issue(4),await issue(5)];
    for(let i=0;i<6;i++)for(let j=i+1;j<6;j++){
      const subset=all.filter((_,k)=>k!==i&&k!==j);
      expect((await inspectProof(net,name,subset)).owner).toBe(owner);
    }
    for(const token of [votes[1],await issue(4,{until:999999}),await issue(4,{net:"0".repeat(64)}),
      await issue(4,{owner:"2".repeat(64)}),await issue(4,{seq:0}),votes[0].slice(0,-6)+"broken"]){
      await expect(inspectProof(net,name,[token,...votes.slice(1)])).rejects.toThrow();
    }
    await expect(inspectProof(net,name,votes.slice(0,3))).rejects.toThrow();
    await expect(inspectProof(net,"other",votes)).rejects.toThrow();
  });
  it("не передаёт второй профиль, список контактов или ключ отправителя при чтении",async()=>{
    const {net,name,owner,votes}=await setup();
    const batch=vi.fn(async()=>[{state:"confirmed",votes,reached:1,reserves:0}]);
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch});
    let book={network:{...net,records:[]},pins:[]} as unknown as MailBook;
    let active=false;
    const api=networkNames("fast","2".repeat(64),()=>{if(!active)throw Error();},()=>book,async edit=>{book=edit(book);});
    await expect(api.request(name,false)).rejects.toThrow();
    expect(batch).not.toHaveBeenCalled();
    active=true;
    expect(await api.request(name,false)).toBe(owner);
    expect(batch).toHaveBeenCalledWith("name-registry",[{op:"registry",key:"fast",value:{root:net.root,name,ticket:null}}]);
    expect(registryGuard(book.network,name)).toBe(owner);
  });
});
