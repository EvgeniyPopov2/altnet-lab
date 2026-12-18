// Решение принимается только по разным проверенным ролям одной передачи.
// Проверки разделены во времени. Это не консенсус при разделении сети.
export function replacement(id:string,seat:number,count:number,ready:Set<number>,
  misses:Map<string,number>,now:number,copying=false){
  if((count!==3&&count!==6)||seat<count||seat>count+(count===6?1:0))return;
  const absent=Array.from({length:count},(_,n)=>n).filter(n=>!ready.has(n));
  const usable=!copying&&absent.length>0&&absent.length<=(count===6?2:1);
  const target=usable?(seat===count?absent[0]:absent.at(-1)):undefined;
  const prefix=id+":";
  for(let n=0;n<count;n++)if(n!==target)misses.delete(prefix+n);
  if(target===undefined)return;
  const key=prefix+target;
  const start=misses.get(key);
  if(start===undefined||start>now||now-start>600000){misses.set(key,now);return;}
  // При единственном пропуске второй резерв даёт первому время закончить.
  const wait=seat>count&&absent.length===1?180000:60000;
  if(now-start>=wait)return target;
}

export function riskMessage(count:number,total:number,standby:number){
  const needed=total===6?4:total===3?2:1;
  const spare=count-needed;
  const status=spare<0?"Недостаточно частей. Оставьте отправителя в сети.":
    spare===0?"Доступно без запаса.":spare===1?"Есть запас на отказ одного хранителя.":"Есть запас на отказ двух хранителей.";
  return "Фрагменты · "+count+" из "+total+". "+status+(standby?" Резерв ждёт · "+standby+".":"");
}
