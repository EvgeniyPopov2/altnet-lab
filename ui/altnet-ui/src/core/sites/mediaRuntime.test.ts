import { runInNewContext } from "node:vm";
import { describe, expect, it, vi } from "vitest";
import { MEDIA_RUNTIME } from "./mediaRuntime";

// Исполняем ровно тот обработчик, чей хеш разрешён в изолированном документе.
function player(stage=false) {
  let now = 0, end = 0, first = 0;
  const messages: {at: number}[] = [];
  const parent = { postMessage: (m: {at:number}) => messages.push(m) };
  const page = new EventTarget();
  const button = Object.assign(new EventTarget(), {remove: vi.fn()});
  class Video extends EventTarget {
    currentTime = 0;
    playbackRate = 1;
    duration = 180;
    paused = true;
    seeking = false;
    localName = "video";
    setAttribute() {}
    removeAttribute() {}
    before() {}
    getAttribute(key:string) { return key === "data-alt-src" ? "0" : stage && key === "class" ? "an-stage" : null; }
    load() { stream.dispatchEvent(new Event("sourceopen")); }
    async play() { this.paused = false; }
  }
  const video = new Video();
  const buffer = Object.assign(new EventTarget(), {
    buffered: {length:1,start:()=>first,end:()=>end}, updating:false, abort:vi.fn(),
    appendBuffer:vi.fn(()=>{buffer.dispatchEvent(new Event("updateend"));}),
    remove:vi.fn((_from:number,to:number)=>{first=to; buffer.dispatchEvent(new Event("updateend"));}),
  });
  const stream=Object.assign(new EventTarget(), {readyState:"open",addSourceBuffer:()=>buffer});
  class MediaSource {
    static isTypeSupported(){return true;}
    constructor(){return stream;}
  }
  const revoke = vi.fn();
  let fire: (()=>void)|undefined;
  const cancel = vi.fn(()=>{fire=undefined;});
  runInNewContext(MEDIA_RUNTIME, {
    setTimeout:(cb:()=>void,ms:number)=>{expect(ms).toBe(4000);fire=cb;return 0;},
    clearTimeout:cancel,
    MediaSource, HTMLVideoElement:Video, HTMLAudioElement:class {}, IntersectionObserver:class {},
    URL:{createObjectURL:()=>"blob:film",revokeObjectURL:revoke}, performance:{now:()=>now},
    Option:class {},
    document:{body:{classList:{toggle:vi.fn()}},querySelectorAll:()=>[video],querySelector:()=>({append:vi.fn(),prepend:vi.fn()}),
      createElement:(tag:string)=>tag==="select"?Object.assign(new EventTarget(),{add:vi.fn(),setAttribute:vi.fn(),value:"-1",options:[{textContent:""}]}):button},
    addEventListener:page.addEventListener.bind(page), parent,
  });
  const emit=(type="timeupdate")=>video.dispatchEvent(new Event(type));
  const respond=(start:number,until:number,delay=50,source=parent,music=false,size=4,levels?:number[])=>{
    now+=delay;
    if(source===parent)end=until;
    const event=Object.assign(new Event("message"),{source,data:{type:"altnet.media-result",id:0,
      part:{mime:"video/webm",start,end:until,duration:180,music,levels,bytes:new Uint8Array(size)}}});
    page.dispatchEvent(event);
  };
  const position=(at:number)=>page.dispatchEvent(Object.assign(new Event("message"),{source:parent,data:{type:"altnet.movie-position",at}}));
  const seek=(at:number)=>page.dispatchEvent(Object.assign(new Event("message"),{
    source:parent,data:{type:"altnet.stage-control",op:"seek",at}
  }));
  return {page,button,video,buffer,revoke,emit,respond,messages,position,seek,expire:()=>fire?.(),cancel};
}

describe("Запас потокового видео",()=>{
  it("отличает перегрузку декодера от разовой потери кадров и перемотки",()=>{
    for(const mode of ["single","repeat","seek"]){
      const p=player(true);
      let totalVideoFrames=24,droppedVideoFrames=0;
      Object.assign(p.video,{videoHeight:1080,getVideoPlaybackQuality:()=>({totalVideoFrames,droppedVideoFrames})});
      p.position(0);p.emit("click");p.respond(0,30,50,undefined,false,4,[360,720,1080]);
      p.emit();
      totalVideoFrames+=24;droppedVideoFrames+=4;p.emit();
      if(mode==="seek")p.emit("seeking");
      totalVideoFrames+=24;droppedVideoFrames+=mode==="single"?1:4;
      p.video.currentTime=29;p.emit();
      expect(p.messages.filter(m=>"type" in m&&m.type==="altnet.media").at(-1)).toMatchObject({
        overloaded:mode==="repeat",at:30.001,
      });
    }
  });
  it("отбрасывает запоздавший фрагмент при двух перемотках до открытия дорожки",()=>{
    const p=player(true);
    p.position(0);p.emit("click");
    p.seek(11);p.seek(34);
    expect(p.messages.map(m=>m.at)).toEqual([0]);
    p.respond(0,8);
    expect(p.buffer.appendBuffer).not.toHaveBeenCalled();
    expect(p.messages.map(m=>m.at)).toEqual([0,34]);
    p.respond(32,40);
    expect(p.video.currentTime).toBe(34);
    expect(p.buffer.appendBuffer).toHaveBeenCalledTimes(1);
  });
  it("до действия зрителя ничего не загружает, удерживает только один запрос и сверяет окно",()=>{
    const p=player();
    expect(p.messages).toHaveLength(0);
    p.emit("click");
    p.emit("click");
    p.respond(0,2,100,{postMessage:()=>0});
    expect(p.buffer.appendBuffer).not.toHaveBeenCalled();
    p.respond(0,2);
    p.emit();p.emit("waiting");p.emit();
    expect(p.messages.map(m=>m.at)).toEqual([0,2.001]);
    p.respond(2,4);
    expect(p.messages).toHaveLength(2);
  });
  it("принимает позицию только от родителя, не читает до нажатия и сообщает время просмотра",()=>{
    const p=player();
    const position=(at:number,source=parent)=>p.page.dispatchEvent(Object.assign(new Event("message"),{
      source,data:{type:"altnet.movie-position",at}}));
    const parent={};
    position(40);
    expect(p.messages).toHaveLength(0);
    p.emit("click");
    expect(p.messages[0].at).toBe(0);
    const r=player();
    r.position(NaN);r.position(15);
    expect(r.messages).toEqual([]);
    r.emit("click");expect(r.messages[0].at).toBe(15);
    r.respond(14,18);
    expect(r.video.currentTime).toBe(15);
    r.video.currentTime=16.5;r.emit("pause");
    expect(r.messages).toContainEqual({type:"altnet.movie-progress",id:0,at:16.5,ended:false});
  });
  it("ждёт второй короткий фрагмент, но ограничивает ожидание запуска",()=>{
    for(const timeout of [false,true]){
      const p=player();
      p.emit("click");p.respond(0,2);
      expect(p.video.paused).toBe(true);
      if(timeout)p.expire();
      else p.respond(2,4);
      expect(p.video.paused).toBe(false);
      expect(p.cancel).toHaveBeenCalledOnce();
      expect(p.messages).toHaveLength(2);
    }
  });
  it("отменяет отложенный запуск при перемотке, паузе или уходе со страницы",()=>{
    for(const action of ["seeking","pause","pagehide"]){
      const p=player();
      p.emit("click");p.respond(0,2);
      if(action==="pagehide")p.page.dispatchEvent(new Event(action));
      else p.emit(action);
      p.expire();p.respond(2,4);
      expect(p.video.paused).toBe(true);
      expect(p.cancel).toHaveBeenCalledOnce();
    }
  });
  it("запрашивает раньше после медленного чтения и при ускорении",()=>{
    for(const mode of ["normal","slow","accelerated","stalled"]){
      const p=player();
      p.emit("click"); p.respond(0,4);
      p.video.currentTime=1;
      p.emit();
      p.respond(4,16,mode==="slow"?4100:50);
      p.video.currentTime=5;
      if(mode==="accelerated")p.video.playbackRate=2;
      p.emit(mode==="stalled"?"waiting":"ratechange");
      expect(p.messages.length,mode).toBe(mode==="normal"?2:3);
    }
  });
  it.each([
    {music:true, end:42, next:true},
    {music:false, end:42, next:false},
    {music:false, end:36, next:true},
    {music:true, end:56, next:false},
  ])("поддерживает ограниченный запас в плеере $music до $end с",({music,end,next})=>{
    const p=player(true);
    p.position(0); p.emit("click"); p.respond(0,8,50,undefined,music);
    // Первый фрагмент запускается сразу, без ожидания наполнения буфера.
    expect(p.video.paused).toBe(false);
    expect(p.messages).toHaveLength(1);
    p.video.currentTime=2;p.emit();
    p.respond(8,end,50,undefined,music);
    p.video.currentTime=14;p.emit();
    const asked=p.messages.filter(m=>Math.abs(m.at-end-.001)<.01);
    expect(asked).toHaveLength(next?1:0);
  });
  it("не раздувает запас для тяжёлого видео и сбрасывает опережение при перемотке",()=>{
    const p=player(true);
    p.position(0);p.emit("click");p.respond(0,8,50,undefined,false,10*1024*1024);
    p.video.currentTime=3;p.emit();
    p.respond(8,24);
    p.video.currentTime=6;p.emit();
    expect(p.messages.some(m=>m.at>24)).toBe(false);
    p.video.currentTime=12;p.emit();
    expect(p.messages.at(-1)?.at).toBeCloseTo(24.001);
    p.video.currentTime=90;p.video.seeking=true;p.emit("seeking");
    p.respond(24,28);expect(p.messages.at(-1)?.at).toBe(90);
    p.video.seeking=false;p.respond(90,98);
    expect(p.messages.some(m=>m.at>90)).toBe(false);
  });
  it("после паузы не продолжает фоновое чтение и не применяет устаревший ответ при перемотке",()=>{
    const p=player();
    p.emit("click"); p.respond(0,2);
    p.video.paused=false;p.emit("play");
    p.video.paused=true;p.emit("pause");p.respond(2,4);
    p.video.currentTime=3.9; p.emit();
    expect(p.messages).toHaveLength(2);
    p.video.paused=false;p.emit("play");
    p.video.currentTime=65;p.video.seeking=true;p.emit("seeking");
    p.respond(4,6);
    expect(p.buffer.appendBuffer).toHaveBeenCalledTimes(2);
    expect(p.messages.at(-1)?.at).toBe(65);
    p.page.dispatchEvent(new Event("pagehide"));
    p.respond(64,68);
    expect(p.buffer.appendBuffer).toHaveBeenCalledTimes(2);
    expect(p.revoke).toHaveBeenCalledWith("blob:film");
  });
  it("сокращает историю только с запасом впереди и оставляет последние 24 секунды",()=>{
    const p=player();
    p.emit("click");p.respond(0,60);
    p.video.currentTime=50;p.emit();
    expect(p.buffer.remove).toHaveBeenCalledWith(0,26);
    expect(p.buffer.remove).toHaveBeenCalledTimes(1);
  });
});
