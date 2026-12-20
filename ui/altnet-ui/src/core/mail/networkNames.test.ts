import {afterEach,describe,expect,it,vi} from "vitest";
import {digest,keypair,sign} from "../identity/accountCrypto";
import * as native from "../nativeWorkspaceRecords";
import {inspectProof,inspectRoot,loadNetwork,networkNames} from "./networkNames";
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
