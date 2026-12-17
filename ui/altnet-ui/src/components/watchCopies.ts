// Событие не содержит данных профиля. Читаем сводку из открытого сеанса,
// объединяем частые сигналы и не теряем изменение во время чтения.
export function watchCopies(read:()=>Promise<void>,interval:number,stop:()=>void){
  let active=true,reading=false,pending=false;
  let delay:number|undefined;
  const refresh=async()=>{
    if(!active||document.hidden)return;
    if(reading){pending=true;return;}
    reading=true;
    try{await read();}
    finally{
      reading=false;
      if(pending&&active){pending=false;changed();}
    }
  };
  const changed=()=>{
    if(delay===undefined)delay=window.setTimeout(()=>{delay=undefined;void refresh();},250);
  };
  const timer=window.setInterval(refresh,interval);
  document.addEventListener("visibilitychange",refresh);
  window.addEventListener("altnet:copies-changed",changed);
  return ()=>{
    active=false;stop();
    window.clearTimeout(delay);window.clearInterval(timer);
    document.removeEventListener("visibilitychange",refresh);
    window.removeEventListener("altnet:copies-changed",changed);
  };
}
