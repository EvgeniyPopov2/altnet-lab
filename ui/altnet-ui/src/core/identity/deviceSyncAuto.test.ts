import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";

const mock=vi.hoisted(()=>({enabled:true,profile:"fast",version:"a".repeat(64),
  status:{device:"b".repeat(64),route:"searching",state:"none",version:null as string|null},
  incoming:null as null|{device:string;id:string;token:string},calls:[] as {op:string;arg:unknown}[],fail:false,
  pollGate:null as null|Promise<{room:string|null}>,storedConflict:false,prepareFail:false,rosterApplied:0}));
vi.mock("./deviceSyncPreferences",()=>({autoDeviceSyncEnabled:()=>mock.enabled}));
vi.mock("../settings/profile",()=>({getPrivacyProfile:()=>mock.profile}));
vi.mock("./accountService",()=>({accountService:{
  getSnapshot:()=>({status:"unlocked",profiles:{fast:{deviceId:"a".repeat(64),devices:[{id:"a".repeat(64),revoked:false},{id:"b".repeat(64),revoked:false}]}}}),
  receiveOwnDevicePacket:async()=>{if(mock.fail)throw Error("Нет места");return {conflicts:[],incomplete:[]};},
  getOwnDeviceSyncStatus:async()=>({conflicts:mock.storedConflict?[{}]:[],incomplete:[]}),
  ownDeviceSyncVersion:async()=>mock.version,
  prepareOwnDevicePacketForQueue:async()=>{if(mock.prepareFail)throw Error("История отозвана");return {packet:"alt-device-sync-v2.fixture",version:mock.version};},
  prepareOwnRosterPacket:async()=>"alt-device-roster-v1.fixture",
  receiveOwnRosterPacket:async()=>{if(mock.fail)throw Error("Нет места");mock.rosterApplied++;return {changed:true};},
}}));
vi.mock("../rtc/contactAir",()=>({airRequest:async(op:string,arg:unknown)=>{
  mock.calls.push({op,arg});
  if(op==="airOwnSyncNext")return mock.incoming;
  if(op==="airOwnSyncStatus")return mock.status;
  if(op==="airPoll")return mock.pollGate ?? {room:null};
  return {};
}}));

beforeEach(()=>{vi.resetModules();mock.enabled=true;mock.profile="fast";mock.version="a".repeat(64);
  mock.status={device:"b".repeat(64),route:"searching",state:"none",version:null};mock.incoming=null;mock.calls=[];mock.fail=false;mock.pollGate=null;mock.storedConflict=false;mock.prepareFail=false;mock.rosterApplied=0;
  vi.stubGlobal("window",{dispatchEvent:vi.fn()});});
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});

describe("Автоматическая очередь своих устройств",()=>{
  it("не применяет ручной пакет во время звонка и удерживает окно в поле",async()=>{
    const m=await import("./deviceSyncAuto"),apply=vi.fn(async()=>"accepted");
    vi.stubGlobal("window",{dispatchEvent:vi.fn(),altNetVoice:{air:()=>{}}});
    mock.pollGate=Promise.resolve({room:"active"});
    await expect(m.guardManualDeviceImport("fast",apply)).rejects.toThrow(/Завершите звонок/);
    expect(apply).not.toHaveBeenCalled();
    const lease=m.beginAnonymousCall();
    await expect(m.guardManualDeviceImport("anon",apply)).rejects.toThrow(/Завершите звонок/);
    expect(apply).not.toHaveBeenCalled();m.finishAnonymousCall(lease);
    expect(m.beginOwnSyncCall()).toBe(true);m.endOwnSyncCall();
  });
  it("позднее завершение старой комнаты не открывает импорт во время новой",async()=>{
    const m=await import("./deviceSyncAuto"),old=m.beginAnonymousCall(),current=m.beginAnonymousCall();
    m.finishAnonymousCall(old);
    await expect(m.guardManualDeviceImport("anon",async()=>true)).rejects.toThrow(/Завершите звонок/);
    m.finishAnonymousCall(current);await expect(m.guardManualDeviceImport("anon",async()=>true)).resolves.toBe(true);
  });
  it("не даёт начать звонок, пока вручную принимаются данные",async()=>{
    const m=await import("./deviceSyncAuto");let release!:()=>void,started!:()=>void;
    const wait=new Promise<void>(resolve=>{release=resolve;}),entered=new Promise<void>(resolve=>{started=resolve;});
    const importWork=m.guardManualDeviceImport("anon",async()=>{started();await wait;return true;});
    await entered;expect(m.beginOwnSyncCall()).toBe(false);release();await expect(importWork).resolves.toBe(true);
    expect(m.beginOwnSyncCall()).toBe(true);m.endOwnSyncCall();
  });
  it("при недоступной истории отправляет только карточку и явно не заявляет синхронизацию данных",async()=>{
    const m=await import("./deviceSyncAuto");mock.prepareFail=true;
    await m.pumpOwnFastSync();
    const queued=mock.calls.find(c=>c.op==="airOwnSyncSend")?.arg as {token:string};
    expect(queued.token).toMatch(/^alt-device-roster-v1\./);
    expect(m.ownFastSyncLastError()).toMatch(/только карточка/i);
  });
  it("подтверждает карточку только после её сохранения; сбой не подтверждает",async()=>{
    const {digest}=await import("./accountCrypto"),m=await import("./deviceSyncAuto"),token="alt-device-roster-v1.fixture";
    mock.incoming={device:"b".repeat(64),id:await digest(token),token};
    await m.pumpOwnFastSync();expect(mock.rosterApplied).toBe(1);
    expect(mock.calls.some(c=>c.op==="airOwnSyncAck")).toBe(true);
  });
  it("при отказе хранения roster не выдаёт подтверждение",async()=>{
    const {digest}=await import("./accountCrypto"),m=await import("./deviceSyncAuto"),token="alt-device-roster-v1.fixture";
    mock.incoming={device:"b".repeat(64),id:await digest(token),token};mock.fail=true;
    await m.pumpOwnFastSync();expect(mock.rosterApplied).toBe(0);
    expect(mock.calls.some(c=>c.op==="airOwnSyncAck")).toBe(false);
  });
  it("работает только в быстром профиле с явным включением и ставит зафиксированную версию в очередь",async()=>{
    const {pumpOwnFastSync}=await import("./deviceSyncAuto");
    mock.enabled=false;await pumpOwnFastSync();expect(mock.calls).toEqual([]);
    mock.enabled=true;mock.profile="anon";await pumpOwnFastSync();expect(mock.calls).toEqual([]);
    mock.profile="fast";await pumpOwnFastSync();
    expect(mock.calls.map(c=>c.op)).toEqual(["airPoll","airOwnSyncNext","airOwnSyncStatus","airOwnSyncSend"]);
    expect(mock.calls.at(-1)!.arg).toMatchObject({device:"b".repeat(64),version:mock.version});
  });
  it("не подтверждает пакет при ошибке фиксации, но продолжает обработку очереди",async()=>{
    const {digest}=await import("./accountCrypto"),{pumpOwnFastSync}=await import("./deviceSyncAuto");
    const token="alt-device-sync-v2.valid";
    mock.incoming={device:"b".repeat(64),id:await digest(token),token};mock.fail=true;
    await pumpOwnFastSync();
    expect(mock.calls.some(c=>c.op==="airOwnSyncAck")).toBe(false);
    expect(mock.calls.some(c=>c.op==="airOwnSyncSend")).toBe(true);
    expect(window.dispatchEvent).toHaveBeenCalled();
  });
  it("после подтверждения старой версии ставит более новую отдельно",async()=>{
    const now=vi.spyOn(Date,"now").mockReturnValue(10000),{pumpOwnFastSync}=await import("./deviceSyncAuto");
    await pumpOwnFastSync();
    mock.status={...mock.status,state:"accepted",version:"a".repeat(64)};mock.version="c".repeat(64);mock.calls=[];
    now.mockReturnValue(16000);await pumpOwnFastSync();
    expect(mock.calls.find(c=>c.op==="airOwnSyncSend")?.arg).toMatchObject({version:"c".repeat(64)});
  });
  it("не принимает контактные изменения во время активной комнаты",async()=>{
    const {pumpOwnFastSync}=await import("./deviceSyncAuto");
    await pumpOwnFastSync(true);
    expect(mock.calls).toEqual([]);
  });
  it("не позволяет начать комнату во время применения и не применяет во время старта",async()=>{
    const {digest}=await import("./accountCrypto"),m=await import("./deviceSyncAuto");
    const token="alt-device-sync-v2.valid";
    mock.incoming={device:"b".repeat(64),id:await digest(token),token};
    let release!:(v:{room:string|null})=>void;
    mock.pollGate=new Promise(resolve=>{release=resolve;});
    const pending=m.pumpOwnFastSync();
    await vi.waitFor(()=>expect(mock.calls.some(c=>c.op==="airPoll")).toBe(true));
    expect(m.beginOwnSyncCall()).toBe(false);
    release({room:null});await pending;
    expect(m.beginOwnSyncCall()).toBe(true);m.endOwnSyncCall();
  });
  it("оставляет входящий пакет в очереди, если звонок уже начинает подключаться",async()=>{
    const {digest}=await import("./accountCrypto"),m=await import("./deviceSyncAuto"),token="alt-device-sync-v2.valid";
    mock.incoming={device:"b".repeat(64),id:await digest(token),token};
    expect(m.beginOwnSyncCall()).toBe(true);await m.pumpOwnFastSync();
    expect(mock.calls.some(c=>c.op==="airPoll" || c.op==="airOwnSyncAck")).toBe(false);m.endOwnSyncCall();
  });
  it("после перезапуска заново показывает сохранённый конфликт",async()=>{
    mock.storedConflict=true;
    const m=await import("./deviceSyncAuto");await m.pumpOwnFastSync();
    expect(m.ownFastSyncLastError()).toMatch(/требуют проверки/);
    expect(window.dispatchEvent).toHaveBeenCalled();
  });
});
