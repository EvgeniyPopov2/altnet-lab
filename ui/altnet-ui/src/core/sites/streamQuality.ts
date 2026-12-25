import { BLOCK } from "./film";

// Подсказка от встроенного плеера влияет только на выбор из проверенных
// дорожек. В ней нет адресов, идентификаторов и данных других вкладок.
export type Playback = { reserve: number; rate: number; stalled: boolean; overloaded?:boolean; sound?:number; subtitles?:number };
export function playbackState(value: Partial<Playback>): Playback {
  const {reserve,rate,stalled}=value;
  return {
    reserve:typeof reserve==="number"&&Number.isFinite(reserve)?Math.max(0,Math.min(60,reserve)):0,
    rate:typeof rate==="number"&&Number.isFinite(rate)?Math.max(0.25,Math.min(4,rate)):1,
    stalled:stalled===true,
    ...(value.overloaded===true?{overloaded:true}:{}),
  };
}

// Измеряем полезные байты, включая в затраченное время получение, повторы и
// проверку. Быстрая сборка фрагмента из памяти не является новым измерением.
export class StreamQuality {
  private speed=0;
  private history:{bytes:number;seconds:number}[]=[];
  private cooldown=0;
  private attempts=0;
  private fresh=false;
  private stable=0;
  private late=false;
  private current=0;
  private measured=0;
  private opened=new Set<number>();
  private readonly rates:readonly number[];
  constructor(rates:readonly number[]) { this.rates=rates; }

  sample(bytes:number,seconds:number) {
    if(!Number.isFinite(bytes)||!Number.isFinite(seconds)||bytes<16384||seconds<=0)return;
    // Суммируем байты и время. Короткий хвост тома при той же задержке
    // соединения не должен весить столько же, сколько несколько МиБ.
    const capped=Math.max(seconds,bytes/(this.rates[this.rates.length-1]*5));
    this.history.push({bytes,seconds:capped});
    if(this.history.length>5)this.history.shift();
    // Медленное чтение с повторами может оставаться в пяти последних замерах
    // десятки секунд. Убираем его только после двух быстрых сетевых чтений.
    if(this.history.length>=3){
      const recent=this.history.slice(-2);
      const next=this.rates[Math.min(this.current+1,this.rates.length-1)];
      if(recent[0].bytes+recent[1].bytes>=2*BLOCK &&
        recent.every(s=>s.bytes/s.seconds>next*1.6) &&
        this.history.slice(0,-2).some(s=>s.seconds>=6&&s.bytes/s.seconds<next)){
        this.history=recent;
      }
    }
    this.speed=this.history.reduce((n,x)=>n+x.bytes,0)/this.history.reduce((n,x)=>n+x.seconds,0);
    this.measured+=bytes;
    this.fresh=true;
  }

  select(state:Playback,continuous:boolean) {
    const {rate,reserve,stalled}=state;
    const speed=this.speed/rate;
    if(!continuous){
      this.stable=0;
      this.fresh=false;
      this.late=false;
    }
    const current=this.current;
    if(state.overloaded||stalled||this.late||(speed>0&&speed<this.rates[current]*1.12)){
      let lower=Math.max(0,current-1);
      while(lower>0&&speed>0&&speed<this.rates[lower]*1.12)lower--;
      return lower;
    }
    const next=current+1;
    if(!this.cooldown && this.fresh && this.stable>=2 && next<this.rates.length &&
       speed>this.rates[next]*1.4) {
      // Для новой дорожки нужно прочитать заголовок, найти точку входа
      // и разобрать до двух групп кадров. Считаем полные пары блоков
      // с учётом возможного смещения внутри первого блока. Время загрузки
      // сравниваем с реальным запасом, уже поправленным на темп просмотра.
      const pair=2*BLOCK;
      const reads=Math.ceil((this.rates[next]*4+BLOCK)/pair);
      const bytes=(reads+(this.opened.has(next)?0:1))*pair;
      if(reserve/rate>=Math.max(2,1.5+bytes/this.speed))return next;
    }
    return current;
  }

  begin(level:number) {
    this.measured=0;
    if(level!==this.current){
      this.stable=0;
      this.fresh=false;
    }
  }

  finish(level:number,span:number,elapsed:number,rate:number,failed:boolean,reserve:number) {
    // Пакет может содержать несколько групп кадров. Сравнение только с длиной
    // первой группы в таком случае ошибочно понижало бы разрешение.
    // Учитываем дополнительное покрытие только для крупных пакетов HD
    // при достаточном запасе. Обычный запрос должен уложиться в один фрагмент.
    const opening=level>this.current && reserve>=span*1.5;
    const extra=this.measured>512*1024?Math.min(span,reserve/3):0;
    const covered=opening?span*2:Math.max(span,Math.min(span+extra,this.measured/this.rates[level]));
    this.late=failed||elapsed*rate>covered*0.8;
    // После неудачного повышения выдерживаем паузу в группах кадров.
    // Длительная устойчивая передача возвращает обычную скорость повышения.
    if(level<this.current||failed){
      this.attempts=Math.min(3,this.attempts+1);
      this.cooldown=2**this.attempts;
    }else if(!this.late){
      this.cooldown=Math.max(0,this.cooldown-1);
      if(this.stable>=5)this.attempts=0;
    }
    this.opened.add(level);
    this.current=level;
    this.stable=this.late?0:this.stable+1;
    if(this.late)this.fresh=false;
  }
}
