// Cut positions are in tenths of a second, mono PCM16 at 24 kHz.
export const tick=2400;
export type Selection={from:number;to:number;fade:number};
export function cut(samples:Int16Array,{from,to,fade}:Selection){
  if(![from,to,fade].every(Number.isInteger)||from<0||to-from<5||to-from>600||
     to*tick>samples.length||fade<0||fade>30)throw Error();
  const part=samples.slice(from*tick,to*tick);
  const ramp=Math.min(Math.max(120,fade*tick),part.length/2);
  for(let i=0;i<ramp;i++){
    const x=i/ramp,g=x*x*(3-2*x);
    part[i]=Math.round(part[i]*g);
    part[part.length-i-1]=Math.round(part[part.length-i-1]*g);
  }
  return part;
}
export function peaks(samples:Int16Array,count=112){
  const bars=Array.from({length:count},(_,i)=>{
    let max=0;
    for(let n=Math.floor(i*samples.length/count);n<Math.floor((i+1)*samples.length/count);n++)
      max=Math.max(max,Math.abs(samples[n]));
    return max;
  });
  const top=Math.max(1,...bars);
  return bars.map(n=>Math.max(4,Math.round(n*96/top)));
}
export function stamp(t:number){
  return Math.floor(t/600)+":"+String(Math.floor(t/10)%60).padStart(2,"0")+"."+t%10;
}
export function windowAt(start:number,len:number,total:number){
  const width=Math.max(5,Math.min(total,600,len));
  const from=Math.max(0,Math.min(start,total-width));
  return {from,to:from+width};
}
