import {describe,expect,it,vi} from "vitest";
import {createNativeSecurityState,type NativeSecurityBridge} from "./nativeSecurityState.experimental";

function deferred<T>() {let resolve!:(value:T)=>void,reject!:(error:Error)=>void;
  const promise=new Promise<T>((ok,fail)=>{resolve=ok;reject=fail;});return {promise,resolve,reject};}
const anon={profile:"anon",panic:false,revision:1,sessionLocked:false} as const;
const bridge=():NativeSecurityBridge=>({read:async()=>anon,change:async(profile,panic)=>({profile,panic,revision:2,sessionLocked:true}),lock:async()=>true});

describe("Неподключённая модель нативного состояния безопасности",()=>{
  it("немедленно отзывает снимок при потере владельца и не применяет поздний ответ",async()=>{
    const change=deferred<unknown>(),state=createNativeSecurityState({...bridge(),change:()=>change.promise});
    await state.start();const guard=state.guard("anon"),pending=state.change("fast",false);
    const result=pending.catch(error=>error);state.invalidate();
    expect(state.getSnapshot()).toEqual({status:"error"});expect(()=>guard()).toThrow();
    change.resolve({profile:"fast",panic:false,revision:2,sessionLocked:true});await result;
    expect(state.getSnapshot()).toEqual({status:"error"});expect(state.canUse("fast")).toBe(false);
    state.invalidate();expect(state.getSnapshot()).toEqual({status:"error"});
  });
  it("не разрешает сеть без подтверждения нативной разблокировки",async()=>{
    const missing=createNativeSecurityState({...bridge(),read:async()=>({profile:"anon",panic:false,revision:1})});
    await expect(missing.start()).rejects.toThrow();expect(missing.canUse("anon")).toBe(false);
    const locked=createNativeSecurityState({...bridge(),read:async()=>({...anon,sessionLocked:true})});
    await locked.start();expect(locked.canUse("anon")).toBe(false);expect(()=>locked.guard("anon")).toThrow();
    const changed=createNativeSecurityState(bridge());await changed.start();await changed.change("fast",false);
    expect(changed.canUse("fast")).toBe(false);
    const unsafe=createNativeSecurityState({...bridge(),change:async()=>({profile:"fast",panic:false,revision:2,sessionLocked:false})});
    await unsafe.start();await expect(unsafe.change("fast",false)).rejects.toThrow();
    expect(unsafe.getSnapshot().status).toBe("error");expect(unsafe.canUse("fast")).toBe(false);
  });
  it("без IPC и до завершения загрузки запрещает оба маршрута",async()=>{
    const missing=createNativeSecurityState();expect(missing.canUse("anon")).toBe(false);
    expect(()=>missing.guard("anon")).toThrow();await expect(missing.start()).rejects.toThrow();
    expect(missing.getSnapshot().status).toBe("error");expect(missing.canUse("fast")).toBe(false);
    const response=deferred<unknown>(),ready=createNativeSecurityState({...bridge(),read:()=>response.promise});
    const pending=ready.start();expect(ready.canUse("anon")).toBe(false);
    response.resolve(anon);await pending;expect(ready.canUse("anon")).toBe(true);expect(ready.canUse("fast")).toBe(false);
  });
  it("отзывает старый профиль до перехода, а панику подтверждает только native",async()=>{
    const response=deferred<unknown>(),state=createNativeSecurityState({...bridge(),change:()=>response.promise});
    await state.start();const prior=state.guard("anon");const pending=state.change("fast",true);
    expect(state.getSnapshot()).toEqual({status:"pending",operation:"change"});
    expect(()=>prior()).toThrow();expect(state.canUse("fast")).toBe(false);
    response.resolve({profile:"fast",panic:true,revision:2,sessionLocked:true});await pending;
    expect(state.getSnapshot().status).toBe("ready");expect(state.canUse("fast")).toBe(false);
  });
  it("прерывает ожидаемую смену блокировкой и не применяет поздний ответ",async()=>{
    const response=deferred<unknown>(),stopped=deferred<boolean>(),native=bridge();
    native.change=()=>response.promise;native.lock=()=>stopped.promise;
    const state=createNativeSecurityState(native);await state.start();
    const changing=state.change("fast",false),changeResult=changing.catch(error=>error);
    const locking=state.lock();expect(state.lock()).toBe(locking);
    response.resolve({profile:"fast",panic:false,revision:2,sessionLocked:true});await changeResult;
    expect(state.getSnapshot()).toEqual({status:"pending",operation:"lock"});expect(state.canUse("fast")).toBe(false);
    stopped.resolve(true);await locking;expect(state.getSnapshot().status).toBe("locked");
    await expect(state.start()).rejects.toThrow();expect(state.canUse("anon")).toBe(false);
  });
  it("не запускает смену, если подписчик сразу блокирует при уведомлении",async()=>{
    const native=bridge(),calls=vi.fn(native.change),state=createNativeSecurityState({...native,change:calls});
    await state.start();let locking:Promise<void>|undefined;
    state.subscribe(()=>{const snapshot=state.getSnapshot();if(snapshot.status==="pending"&&snapshot.operation==="change")locking=state.lock();});
    await expect(state.change("fast",false)).rejects.toThrow();await locking;
    expect(calls).not.toHaveBeenCalled();expect(state.getSnapshot().status).toBe("locked");
  });
  it("не подтверждает запуск или смену после блокировки из обработчика готовности",async()=>{
    const first=createNativeSecurityState(bridge());let lockedOnStart:Promise<void>|undefined;
    first.subscribe(()=>{if(first.getSnapshot().status==="ready")lockedOnStart=first.lock();});
    await expect(first.start()).rejects.toThrow();await lockedOnStart;expect(first.getSnapshot().status).toBe("locked");
    const next=createNativeSecurityState(bridge());await next.start();let lockedOnChange:Promise<void>|undefined;
    next.subscribe(()=>{const s=next.getSnapshot();if(s.status==="ready"&&s.snapshot.profile==="fast")lockedOnChange=next.lock();});
    await expect(next.change("fast",false)).rejects.toThrow();await lockedOnChange;
    expect(next.getSnapshot().status).toBe("locked");expect(next.canUse("fast")).toBe(false);
  });
  it("закрывается при ошибке блокировки или некорректном ответе native",async()=>{
    const wrong=createNativeSecurityState({...bridge(),change:async()=>({profile:"fast",panic:false,revision:1,sessionLocked:true})});
    await wrong.start();await expect(wrong.change("fast",false)).rejects.toThrow();
    expect(wrong.getSnapshot().status).toBe("error");expect(wrong.canUse("fast")).toBe(false);
    const failed=createNativeSecurityState({...bridge(),lock:async()=>{throw Error("not stopped");}});
    await failed.start();await expect(failed.lock()).rejects.toThrow();
    expect(failed.getSnapshot().status).toBe("error");expect(failed.canUse("anon")).toBe(false);
    const unconfirmed=createNativeSecurityState({...bridge(),lock:async()=>false});
    await unconfirmed.start();await expect(unconfirmed.lock()).rejects.toThrow();
    expect(unconfirmed.getSnapshot().status).toBe("error");
  });
  it("не вызывает геттеры нативного ответа и отбрасывает запоздалую загрузку",async()=>{
    let read=false;const bad=Object.defineProperty({profile:"anon",revision:1},"panic",{enumerable:true,get(){read=true;return false;}});
    const invalid=createNativeSecurityState({...bridge(),read:async()=>bad});
    await expect(invalid.start()).rejects.toThrow();expect(read).toBe(false);
    const response=deferred<unknown>(),readCall=vi.fn(()=>response.promise),pending=createNativeSecurityState({...bridge(),read:readCall});
    const loading=pending.start(),loadingResult=loading.catch(error=>error),locking=pending.lock();
    response.resolve(anon);await loadingResult;await locking;
    expect(readCall).not.toHaveBeenCalled();
    expect(pending.getSnapshot().status).toBe("locked");expect(pending.canUse("anon")).toBe(false);
  });
  it("не применяет ответ уже начатого native-чтения после блокировки",async()=>{
    const response=deferred<unknown>(),readCall=vi.fn(()=>response.promise),state=createNativeSecurityState({...bridge(),read:readCall});
    const loading=state.start(),loadingResult=loading.catch(error=>error);
    await Promise.resolve();expect(readCall).toHaveBeenCalledOnce();
    await state.lock();response.resolve(anon);await loadingResult;
    expect(state.getSnapshot().status).toBe("locked");expect(state.canUse("anon")).toBe(false);
  });
});
