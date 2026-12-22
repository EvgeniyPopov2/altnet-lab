import {it,expect,vi,afterEach} from "vitest";
import {encodePack,inspectPack,unpack} from "./artPack";
import {bytes,fromBytes} from "./accountCrypto";
import {accountService} from "./accountService";
import * as native from "../nativeWorkspaceRecords";

afterEach(()=>vi.restoreAllMocks());

it("отклоняет чужие поля, некорректный объём, управляющие знаки и активное содержимое до декодирования",()=>{
  const entry={name:"Искра",size:3,data:"R0lG"},p={v:1,title:"Набор",kind:"animated",items:[entry]};
  const read=(x:unknown)=>unpack(bytes(JSON.stringify(x)));
  expect(read(p)).toEqual(p);
  for(const x of [{...p,kind:"html"},{...p,title:"Подмена\u202e"},{...p,items:[]},
    {...p,items:Array(25).fill(entry)},{...p,items:[{...entry,size:12}]},
    {...p,items:[{...entry,source:"https://invalid.invalid"}]},{...p,favorite:true}]){
    expect(()=>read(x)).toThrow();
  }
});
it("в набор входят только очищенные стикеры и названия, у получателя повторная проверка каждого",async()=>{
  const ctl=new AbortController(),guard=()=>ctl.signal.throwIfAborted();
  vi.spyOn(accountService,"uploadSignal").mockReturnValue(ctl.signal);
  const batch=vi.fn(async()=>[bytes("GIF89a-clean").buffer] as unknown[]);
  vi.spyOn(native,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
  const item={file:new File(["private-metadata"],"private.gif",{type:"image/gif"}),name:"Искра",favorite:true};
  const raw=await encodePack("Сигнал","animated",[item,item],guard);
  expect(fromBytes(raw)).not.toMatch(/favorite|private/);
  const pack=unpack(raw);
  expect((await inspectPack(pack,guard,()=>{})).animations).toHaveLength(1);
  expect(batch).toHaveBeenCalledTimes(4);
  batch.mockResolvedValueOnce(["blocked"]);
  await expect(inspectPack(pack,guard,()=>{})).rejects.toThrow();
  ctl.abort();
  await expect(encodePack("Сигнал","animated",[item],guard)).rejects.toThrow();
});
