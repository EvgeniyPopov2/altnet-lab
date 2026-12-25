// Только запросы текущего сеанса. Проверка содержимого и запись идут вне повторов.
export const musicRetries=12;

export function waitForMusic(attempt:number,signal:AbortSignal){
  signal.throwIfAborted();
  const ms=Math.min(12000,600*2**attempt);
  return new Promise<void>((resolve,reject)=>{
    const done=()=>{
      clearTimeout(timer);
      globalThis.removeEventListener?.("online",done);
      signal.removeEventListener("abort",done);
      if(signal.aborted)reject(signal.reason);
      else resolve();
    };
    const timer=setTimeout(done,ms);
    signal.addEventListener("abort",done,{once:true});
    globalThis.addEventListener?.("online",done,{once:true});
  });
}
