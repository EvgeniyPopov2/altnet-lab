import { useEffect, useRef, useState } from "react";

const choices = [
  ["Сигнал", [392, 523, 659]],
  ["Капли", [880, 659, 784, 523]],
  ["Пульс", [330, 330, 440, 440]],
  ["Волна", [262, 330, 392, 523, 392, 330]],
] as const;

export default function SoundPreview({device, volume}:{device:string; volume:number}) {
  const active=useRef<AudioContext|null>(null);
  const [playing,setPlaying]=useState("");
  const [message,setMessage]=useState("");
  function stop(){
    const ctx=active.current;
    active.current=null;
    if(ctx&&ctx.state!=="closed")void ctx.close().catch(()=>{});
  }
  useEffect(()=>stop,[]);
  async function preview(name:string, notes:readonly number[]){
    stop();
    setPlaying("");
    if(playing===name){setMessage("Остановлено");return;}
    if(!volume){setMessage("Увеличьте громкость вывода во вкладке «Голос».");return;}
    let ctx:AudioContext|undefined;
    try{
      ctx=new AudioContext();
      active.current=ctx;
      setPlaying(name);
      setMessage("Подключаем устройство…");
      if(device&&device!=="default"){
        const sink=ctx as AudioContext & {setSinkId?:(id:string)=>Promise<void>};
        if(!sink.setSinkId)throw Error();
        await sink.setSinkId(device);
      }
      if(active.current!==ctx)return;
      await ctx.resume();
      if(active.current!==ctx)return;
      const start=ctx.currentTime+0.02;
      for(const [i,hz] of notes.entries()){
        const tone=ctx.createOscillator(), envelope=ctx.createGain(), t=start+i*0.165;
        tone.frequency.value=hz;
        envelope.gain.setValueAtTime(0,t);
        envelope.gain.linearRampToValueAtTime(Math.min(1,volume/100)*0.16,t+0.012);
        envelope.gain.exponentialRampToValueAtTime(0.0001,t+0.155);
        tone.connect(envelope).connect(ctx.destination);
        if(i===notes.length-1)tone.onended=()=>{
          if(active.current!==ctx)return;
          stop();
          setPlaying("");
          setMessage("Воспроизведение завершено · "+name);
        };
        tone.start(t);
        tone.stop(t+0.16);
      }
      setMessage("Воспроизводится · "+name);
    }catch{
      if(ctx&&active.current!==ctx)return;
      stop();
      setPlaying("");
      setMessage("Не удалось воспроизвести сигнал. Проверьте разрешение на звук и выбранное устройство вывода.");
    }
  }
  return <section className="space-y-4" data-sound-preview>
    <h3 className="font-semibold">Звуковая панель</h3>
    <p>Проверьте громкость на этом устройстве. В «Эфир» сигналы не передаются.</p>
    <div className="grid grid-cols-2 gap-3">
      {choices.map(([name,notes])=><button type="button" className="rounded-xl border border-white/10 bg-white/5 px-4 py-3 text-left hover:bg-white/10"
        key={name} aria-pressed={playing===name} onClick={()=>void preview(name,notes)}>
        <b>{name}</b><small className="block">{playing===name?"Остановить":"Прослушать"}</small>
      </button>)}
    </div>
    <p role="status">{message}</p>
  </section>;
}
