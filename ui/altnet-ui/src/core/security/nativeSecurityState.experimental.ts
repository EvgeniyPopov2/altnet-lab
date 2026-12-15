/**
 * Изолированная UI-модель; не подключена к приложению и не управляет Tor.
 * Один privileged native-владелец обязан самостоятельно проверять окно,
 * поколение, сетевой маршрут и блокировку перед каждым реальным действием.
 * UI-проверка ниже не заменяет нативный guard, CAS или закрытие соединений.
 */
export type NativeProfile="anon"|"fast";
export type NativeSecuritySnapshot=Readonly<{profile:NativeProfile;panic:boolean;revision:number;sessionLocked:boolean}>;
export type NativeSecurityState=
  | Readonly<{status:"loading"}>
  | Readonly<{status:"pending";operation:"change"|"lock"}>
  | Readonly<{status:"ready";snapshot:NativeSecuritySnapshot}>
  | Readonly<{status:"locked"}>
  | Readonly<{status:"error"}>;
export type NativeSecurityBridge={
  read():Promise<unknown>;
  /** Native обязан отвергнуть ожидаемую revision до любой фиксации. */
  change(profile:NativeProfile,panic:boolean,expectedRevision:number):Promise<unknown>;
  /** Выполняется нативным владельцем; успех означает завершённый барьер. */
  lock():Promise<boolean>;
};

function verifiedSnapshot(value:unknown):NativeSecuritySnapshot {
  if(!value||typeof value!=="object")throw Error("native state unavailable");
  const descriptors=Object.getOwnPropertyDescriptors(value);
  if(Object.keys(descriptors).sort().join(",")!=="panic,profile,revision,sessionLocked" ||
     Object.values(descriptors).some(item=>!("value" in item)))throw Error("native state unavailable");
  const profile=descriptors.profile.value,panic=descriptors.panic.value,revision=descriptors.revision.value,sessionLocked=descriptors.sessionLocked.value;
  if((profile!=="anon"&&profile!=="fast")||typeof panic!=="boolean"||typeof sessionLocked!=="boolean"||!Number.isSafeInteger(revision)||revision<0)
    throw Error("native state unavailable");
  return Object.freeze({profile,panic,revision,sessionLocked});
}

export function createNativeSecurityState(bridge?:NativeSecurityBridge) {
  let state:NativeSecurityState=Object.freeze({status:"loading"});
  let epoch=0,starting:Promise<void>|undefined,locking:Promise<void>|undefined;
  const listeners=new Set<()=>void>();
  function publish(next:NativeSecurityState) {
    state=Object.freeze(next);
    // Состояние уже отозвано; ошибка одного наблюдателя не отменяет запрет.
    for(const listener of listeners)try{listener();}catch{/* UI subscriber failure */}
  }
  function active(profile:NativeProfile,issued:number) {
    return epoch===issued && state.status==="ready" && !state.snapshot.panic && !state.snapshot.sessionLocked && state.snapshot.profile===profile;
  }
  const isPending=()=>state.status==="pending";
  const isReady=()=>state.status==="ready";
  function guard(profile:NativeProfile) {
    if((profile!=="anon"&&profile!=="fast")||!active(profile,epoch))throw Error("network unavailable");
    const issued=epoch;
    // Caller must invoke again after await; native must independently enforce it.
    return ()=>{if(!active(profile,issued))throw Error("network unavailable");};
  }
  function start():Promise<void> {
    if(state.status!=="loading")return Promise.reject(Error("state unavailable"));
    if(starting)return starting;
    const issued=epoch;
    starting=Promise.resolve().then(async()=>{
      try {
        if(!bridge)throw Error("native bridge unavailable");
        if(epoch!==issued||state.status!=="loading")throw Error("state changed");
        const snapshot=verifiedSnapshot(await bridge.read());
        if(epoch!==issued||state.status!=="loading")throw Error("state changed");
        publish({status:"ready",snapshot});
        if(epoch!==issued||!isReady())throw Error("state changed");
      }catch(error){if(epoch===issued&&state.status==="loading")publish({status:"error"});throw error;}
    });
    return starting;
  }
  async function change(profile:NativeProfile,panic:boolean):Promise<void> {
    if((profile!=="anon"&&profile!=="fast")||typeof panic!=="boolean"||state.status!=="ready"||!bridge)
      throw Error("state unavailable");
    const prior=state.snapshot,issued=++epoch;
    // Revoke before notifying subscribers or invoking any asynchronous IPC.
    publish({status:"pending",operation:"change"});
    try {
      if(epoch!==issued||!isPending())throw Error("state changed");
      const next=verifiedSnapshot(await bridge.change(profile,panic,prior.revision));
      if(epoch!==issued||!isPending())throw Error("state changed");
      if(prior.revision===Number.MAX_SAFE_INTEGER||next.revision!==prior.revision+1||next.profile!==profile||next.panic!==panic||!next.sessionLocked)
        throw Error("native state mismatch");
      publish({status:"ready",snapshot:next});
      if(epoch!==issued||!isReady())throw Error("state changed");
    }catch(error){if(epoch===issued)publish({status:"error"});throw error;}
  }
  function lock():Promise<void> {
    if(locking)return locking;
    const issued=++epoch;
    let resolve!:()=>void,reject!:(error:unknown)=>void;
    locking=new Promise<void>((ok,fail)=>{resolve=ok;reject=fail;});
    // Register the shared barrier before notifying reentrant subscribers.
    publish({status:"pending",operation:"lock"});
    void Promise.resolve().then(async()=>{
      if(!bridge)throw Error("native bridge unavailable");
      if(await bridge.lock()!==true)throw Error("native lock unconfirmed");
      if(epoch!==issued||state.status!=="pending")throw Error("state changed");
      publish({status:"locked"});
    }).then(resolve,error=>{if(epoch===issued)publish({status:"error"});reject(error);});
    return locking;
  }
  /** Только отзывает UI-snapshot; остановка сети и Tor остаётся обязанностью native. */
  function invalidate():void {
    if(state.status==="error"||state.status==="locked")return;
    ++epoch;
    publish({status:"error"});
  }
  return Object.freeze({
    getSnapshot:()=>state,
    subscribe(listener:()=>void){listeners.add(listener);return ()=>listeners.delete(listener);},
    start,change,lock,guard,invalidate,
    canUse:(profile:NativeProfile)=>active(profile,epoch),
  });
}
