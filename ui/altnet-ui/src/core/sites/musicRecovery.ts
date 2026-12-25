// Только запросы текущего сеанса. Проверка содержимого и запись идут вне повторов.
export const musicRetries=12;

export function waitForMusic(attempt:number,signal:AbortSignal){
  return waitForConnection(Math.min(12000,600*2**attempt),signal);
}

// Во время воспроизведения повторяем чаще, пока ещё есть шанс успеть
// до конца буфера. Дальше бережём трафик. Очередь загрузок независима.
const delays=[600,1200,2400,3000,3000,3000,3000,3000,6000,12000,12000,12000,12000,12000,12000];
export const playbackRetries=delays.length;
export function waitForPlayback(attempt:number,signal:AbortSignal){
  return waitForConnection(delays[attempt],signal);
}

function waitForConnection(ms:number,signal:AbortSignal){
  signal.throwIfAborted();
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
