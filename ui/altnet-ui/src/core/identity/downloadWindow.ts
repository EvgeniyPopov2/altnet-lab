import type {Provider,ReadTiming} from "./stripes";

// Этот признак выставляет только локальный транспорт. Удалённая сторона
// может вернуть байты, но не команду для повтора.
export class InterruptedRead extends Error {
  constructor(){super("Связь прервалась. Полученные части сохранены.");}
}

function delay(ms:number,signals:AbortSignal[]){
  return new Promise<void>((resolve,reject)=>{
    const clear=()=>{for(const signal of signals)signal.removeEventListener("abort",stop);};
    const stop=()=>{clearTimeout(timer);clear();reject(new DOMException("Загрузка остановлена","AbortError"));};
    const timer=setTimeout(()=>{clear();resolve();},ms);
    for(const signal of signals){
      if(signal.aborted){stop();return;}
      signal.addEventListener("abort",stop,{once:true});
    }
  });
}

// Состояние одной загрузки. Скорости не записываются на диск и не
// переносятся между профилями. Единица измерения — байты за миллисекунду.
export class DownloadWindow {
  readonly times=new Map<Provider,ReadTiming>();
  private rates=new Map<Provider,number>();
  private slowest=Infinity;
  private width=8;
  private stalled=false;
  private attempts=0;
  private retryBudget=12;
  private deadline=0;

  private check:()=>void;
  private signals:AbortSignal[];

  constructor(check:()=>void,signals:AbortSignal[]=[]){
    this.check=check;
    this.signals=signals;
  }

  span(remaining:number){
    this.check();
    return Math.min(this.width,remaining);
  }

  order(peers:Provider[]){
    // После первого диапазона оцениваем по одному новому маршруту за
    // диапазон вместо лишних тестовых скачиваний. Порядок равных стабилен.
    if(!this.rates.size)return peers.slice();
    const unknown=peers.find(p=>!this.rates.has(p));
    const score=(p:Provider)=>p===unknown?Infinity:this.rates.get(p)??0;
    return peers.slice().sort((a,b)=>score(b)-score(a));
  }

  async measure(peer:Provider,bytes:number,read:()=>Promise<ArrayBuffer>){
    this.check();
    const start=performance.now();
    let data:ArrayBuffer;
    try{data=await read();}
    catch(error){
      this.check();
      if(error instanceof InterruptedRead){
        this.stalled=true;
        this.rates.set(peer,0);
        this.times.delete(peer);
      }
      throw error;
    }
    this.check();
    if(data.byteLength!==bytes)throw Error("Неполный ответ.");
    const rate=bytes/Math.max(1,performance.now()-start);
    const previous=this.rates.get(peer);
    const average=previous?(previous+rate)/2:rate;
    this.rates.set(peer,average);
    this.slowest=Math.min(this.slowest,average);
    return data;
  }

  // Уменьшаем порцию после обрыва или при прогнозе дольше 10 с.
  // Два разных порога защищают от колебаний размера на границе.
  advance(bytesPerBlock:number){
    const ms=this.width*bytesPerBlock/this.slowest;
    if(this.stalled||ms>10000)this.width=Math.max(1,this.width/2);
    else if(ms<4200)this.width=Math.min(8,this.width*2);
    this.slowest=Infinity;
    this.stalled=false;
    this.attempts=0;
  }

  async retry(){
    this.check();
    const ms=[1000,2000,4000,8000,16000][this.attempts];
    if(!this.attempts)this.deadline=performance.now()+90000;
    if(!ms||!this.retryBudget||performance.now()+ms>this.deadline)throw new InterruptedRead();
    this.attempts++;
    this.retryBudget--;
    await delay(ms,this.signals);
    this.check();
    if(performance.now()>this.deadline)throw new InterruptedRead();
  }
}
