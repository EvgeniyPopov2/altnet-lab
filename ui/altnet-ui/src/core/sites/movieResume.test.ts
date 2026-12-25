import {beforeEach, expect, it, vi} from "vitest";
import {musicRetries,playbackRetries,waitForMusic} from "./musicRecovery";
import {filmVolume} from "./film";
import {createSitePackage} from "./ipfsSitePackage";
import {fetchMovie,forgetMovie,pendingMovies,storeMovie,watchMovie,type MoviePlan} from "./movieLibrary";

const batch=vi.hoisted(()=>vi.fn());
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({linuxSites:true,batch})}));
beforeEach(()=>{batch.mockReset().mockResolvedValue([true]);});

const parts=await Promise.all(["a","bb"].map(s=>filmVolume(new Blob([s]),0)));
const [first,second]=parts.map(p=>p.cid.toString());
const rows=parts.map((p,i)=>({height:i?720:360,duration:20,container:"webm" as const,
  size:i+1,parts:[p.cid],chunks:p.chunks}));
const site=await createSitePackage("Запись",[{path:"index.html",title:"Запись",html:'<video src="alt-film:0:"></video>'}],
  new Map([["index.html",rows]]));
const {root,car}=site;
const index=car.slice().buffer;
function actions(){return batch.mock.calls.map(([bucket,[row]])=>[bucket,row.op??"fetch",row.key??row.volume]);}
it.each(["fast","anon"] as const)("плеер %s запрашивает только индекс до запуска, затем проверяет части и маршрут",async profile=>{
  const ctrl=new AbortController();
  batch.mockResolvedValueOnce([index]).mockResolvedValueOnce([(await parts[0].car()).slice().buffer]);
  const result=await watchMovie("ipfs://"+root,profile,ctrl.signal);
  expect(result).toMatchObject({cid:root,title:"Запись",duration:20,levels:[360,720]});
  expect(result).not.toHaveProperty("pages");
  expect(batch).toHaveBeenCalledOnce();
  const file=result.loadMedia.film!.file(0,()=>!ctrl.signal.aborted);
  expect(await file.read(0,1)).toEqual(new Uint8Array([97]));
  expect(batch.mock.calls.map(([bucket,[row]])=>[bucket,row.profile,row.cid,row.volume])).toEqual([
    ["site-transport",profile,root,undefined],["site-transport",profile,root,first]]);
  ctrl.abort();
  await expect(file.read(0,1)).rejects.toThrow();
  expect(batch).toHaveBeenCalledTimes(2);
});

it("AltWave запрашивает обновление маршрутов только для нажатия, не для фоновой музыки",async()=>{
  const {signal}=new AbortController();
  batch.mockResolvedValue([index]);
  await watchMovie(root,"anon",signal);
  await watchMovie(root,"anon",signal,false);
  await fetchMovie(root,"anon",signal,{limited:()=>true,before:async()=>{},retryBlock:async()=>{},received(){},verified(){}});
  await watchMovie(root,"fast",signal);
  await watchMovie(root,"fast",signal,false);
  const [click,warm,download,fast,next]=batch.mock.calls.map(([, [row]])=>row);
  expect(click.movieLink).toMatch(/^[a-f0-9]{32}$/);
  expect(fast.mediaIndex).toBe(true);
  for(const entry of [warm,download,next]){
    expect(entry.movieLink).toBeUndefined();
    expect(entry.mediaIndex).toBeUndefined();
  }
  expect(download.profile).toBe("anon");
  expect(next.profile).toBe("fast");
});

const song=await createSitePackage("Трек",[{path:"index.html",title:"Трек",html:'<video src="alt-film:0:"></video>'}],
  new Map([["index.html",[{...rows[0],height:0}]]]));

it.each(["fast","anon"] as const)("скачивание %s разделяет запрос плеера и проверяет CID заново",async profile=>{
  const ctrl=new AbortController();
  const part=(await parts[0].car()).slice().buffer;
  let finish!:(value:ArrayBuffer[])=>void;
  const delayed=new Promise<ArrayBuffer[]>(resolve=>{finish=resolve;});
  batch.mockResolvedValueOnce([song.car.slice().buffer]).mockReturnValueOnce(delayed);
  const {musicStream,loadMedia}=await watchMovie(song.root,profile,ctrl.signal);
  expect(musicStream).toBeDefined();
  const read=loadMedia.film!.file(0,()=>true).read(0,1);
  const transfer={musicStream,limited:()=>true,before:async()=>{},retryBlock:async()=>{},received(){},verified(){}};
  const copy=await fetchMovie(song.root,profile,new AbortController().signal,transfer);
  const save=copy.parts.get(first)!();
  await new Promise(resolve=>setTimeout(resolve,0));
  expect(batch).toHaveBeenCalledTimes(2);
  finish([part]);
  expect(await read).toEqual(new Uint8Array([97]));
  expect(await save).toEqual(new Uint8Array(part));
  expect(batch).toHaveBeenCalledTimes(2);
  new Uint8Array(part).fill(0);
  await expect(copy.parts.get(first)!()).rejects.toThrow();
  expect(batch).toHaveBeenCalledTimes(2);

  // Другой профиль и закрытый плеер не пользуются ответами этого сеанса.
  batch.mockRejectedValue(Error());
  await expect(fetchMovie(song.root,profile==="fast"?"anon":"fast",undefined,transfer)).rejects.toThrow();
  ctrl.abort();
  await expect(fetchMovie(song.root,profile,undefined,transfer)).rejects.toThrow();
  expect(batch).toHaveBeenCalledTimes(4);
});

it("не принимает за видео сайт из подписанной подборки и чужую часть",async()=>{
  const ctrl=new AbortController();
  const page=await createSitePackage("Материал",[{path:"index.html",title:"Ролик",html:"<p>Страница</p>"}]);
  batch.mockResolvedValueOnce([page.car.slice().buffer]).mockResolvedValueOnce([index])
    .mockResolvedValueOnce([(await parts[1].car()).slice().buffer]);
  await expect(watchMovie(page.root,"anon",ctrl.signal)).rejects.toThrow();
  const {loadMedia}=await watchMovie(root,"anon",ctrl.signal);
  await expect(loadMedia.film!.file(0,()=>true).read(0,1)).rejects.toThrow();
  expect(batch).toHaveBeenCalledTimes(3);
  await expect(watchMovie("https://invalid.invalid/"+root,"anon",ctrl.signal)).rejects.toThrow();
  expect(batch).toHaveBeenCalledTimes(3);
});

function local(){
  const a=vi.fn(async()=>parts[0].car()), b=vi.fn(async()=>parts[1].car());
  const movie:MoviePlan={root,car,title:"Запись",tracks:rows,parts:new Map([[first,a],[second,b]])};
  return {a,b,movie};
}

it("после перезапуска запрашивает по сети только отсутствующий том и последним записывает оглавление",async()=>{
  batch.mockResolvedValueOnce([{index,missing:[second]}]).mockResolvedValueOnce([(await parts[1].car()).slice().buffer]);
  const progress=vi.fn();
  const result=await storeMovie(root,progress,new AbortController().signal,"anon");
  expect(result.skipped).toBe(1);
  expect(result.plan.root).toBe(root);
  expect(progress.mock.calls).toEqual([[1,3],[2,3],[3,3]]);
  expect(actions()).toEqual([["media-storage","resume",root],["site-transport","fetch",second],
    ["media-storage","store",second],["media-storage","store",root],["media-storage","cancel",root]]);
  expect(batch.mock.calls[1][1][0]).toMatchObject({profile:"anon",cid:root,volume:second});
});

it("при кратком сбое повторами оплачивается только недостающий блок, с прежним билетом",async()=>{
  const data=new Uint8Array(256*1024+1);
  data[data.length-1]=1;
  const volume=await filmVolume(new Blob([data]),0);
  const name=volume.cid.toString();
  const track={...rows[0],size:data.length,parts:[volume.cid],chunks:volume.chunks};
  const page=await createSitePackage("Запись",[{path:"index.html",title:"Запись",html:'<video src="alt-film:0:"></video>'}],
    new Map([["index.html",[track]]]));
  const {mergeVolumes}=await import("./film");
  const ids=volume.chunks.map(c=>c.toString());
  const full=(await volume.car()).slice().buffer;
  batch.mockResolvedValueOnce([{index:page.car.slice().buffer,missing:[name]}])
    .mockResolvedValueOnce([await mergeVolumes([full],name,[ids[0]])])
    .mockRejectedValueOnce(Error("Обрыв"))
    .mockResolvedValueOnce([await mergeVolumes([full],name,[ids[1]])]);
  const transfer={ticket:3,limited:()=>true,before:vi.fn(),retryBlock:vi.fn(),received:vi.fn(),verified:vi.fn()};
  await storeMovie(page.root,vi.fn(),new AbortController().signal,"fast",transfer);
  expect(transfer.retryBlock.mock.calls).toEqual([[0]]);
  expect(transfer.before.mock.calls).toEqual([[262144],[1],[1]]);
  expect(batch.mock.calls.slice(1,4).map(([, [q]])=>[q.select,q.queueTicket])).toEqual([[[ids[0]],3],[[ids[1]],3],[[ids[1]],3]]);
  expect(transfer.received.mock.calls).toEqual([[262144,262144],[1,262145]]);
});

it("проверяет оглавление до сети и не принимает его под другим CID",async()=>{
  const damaged=index.slice(0);
  new Uint8Array(damaged)[damaged.byteLength-1]^=1;
  batch.mockResolvedValueOnce([{index:damaged,missing:[second]}]);
  await expect(storeMovie(root,vi.fn(),new AbortController().signal,"fast")).rejects.toThrow();
  expect(actions().map(a=>a[1])).toEqual(["resume","cancel"]);
});

it("полностью сохранённые части позволяют закончить без хранителя",async()=>{
  batch.mockResolvedValueOnce([{index,missing:[]}]);
  const result=await storeMovie(root,vi.fn(),new AbortController().signal,"fast");
  expect(result.skipped).toBe(2);
  expect(actions().map(a=>a[1])).toEqual(["resume","store","cancel"]);
});

it("после повторного выбора файла не перечитывает закреплённые тома",async()=>{
  const {a,b,movie}=local();
  batch.mockResolvedValueOnce([{missing:[second]}]);
  await storeMovie(movie,vi.fn(),new AbortController().signal,"fast");
  expect(a).not.toHaveBeenCalled();
  expect(b).toHaveBeenCalledOnce();
  expect(batch.mock.calls[0][1][0].value.remote).toBe(false);
});

it("при остановке не записывает оглавление",async()=>{
  const ctrl=new AbortController();
  batch.mockResolvedValueOnce([{missing:[first,second]}]);
  const {b,movie}=local();
  await expect(storeMovie(movie,n=>{if(n===1)ctrl.abort();},ctrl.signal,"fast")).rejects.toMatchObject({name:"AbortError"});
  expect(b).not.toHaveBeenCalled();
  expect(actions().map(row=>row[2])).toEqual([root,first,root]);
});

it("отклоняет посторонние и повторяющиеся CID до чтения файлов",async()=>{
  for(const missing of [[first,first],[root]]){
    const {movie,a}=local();
    batch.mockResolvedValueOnce([{missing}]).mockResolvedValueOnce([true]);
    await expect(storeMovie(movie,vi.fn(),new AbortController().signal,"fast")).rejects.toThrow("состав");
    expect(a).not.toHaveBeenCalled();
  }
});

it("сразу снимает разрешение при остановке ожидания хранителя",async()=>{
  const ctrl=new AbortController();
  let deliver!:(data:unknown[])=>void;
  let notify!:()=>void;
  const reply=new Promise<unknown[]>(resolve=>{deliver=resolve;});
  const started=new Promise<void>(resolve=>{notify=resolve;});
  batch.mockResolvedValueOnce([{index,missing:[second]}]).mockImplementationOnce(()=>{
    notify();
    return reply;
  });
  const result=storeMovie(root,vi.fn(),ctrl.signal,"fast");
  await started;
  ctrl.abort();
  expect(actions().map(a=>a[1])).toEqual(["resume","fetch","cancel"]);
  deliver([(await parts[1].car()).slice().buffer]);
  await expect(result).rejects.toMatchObject({name:"AbortError"});
  expect(batch).toHaveBeenCalledTimes(3);
});

it("различает недоступного хранителя и отказ хранилища",async()=>{
  batch.mockResolvedValueOnce([{index,missing:[second]}]).mockRejectedValueOnce(Error());
  await expect(storeMovie(root,vi.fn(),new AbortController().signal,"anon")).rejects.toThrow("хранитель");
  const {movie}=local();
  batch.mockResolvedValueOnce([{missing:[second]}]).mockRejectedValueOnce(Error());
  await expect(storeMovie(movie,vi.fn(),new AbortController().signal,"fast")).rejects.toThrow("место");
});

it("убирает только задание, без удаления опубликованных частей",async()=>{
  const row={root,present:1,total:2,remote:true};
  batch.mockResolvedValueOnce([[row]]);
  expect(await pendingMovies()).toEqual([row]);
  await forgetMovie(root);
  expect(actions().map(row=>row[1])).toEqual(["pending","forget"]);
});

it.each(["fast","anon"] as const)("AltWave %s продолжает с прерванного блока после нескольких отказов",async profile=>{
  const data=new Uint8Array(262145);
  data[data.length-1]=1;
  const volume=await filmVolume(new Blob([data]),0);
  const name=volume.cid.toString();
  const track={...rows[0],height:0,size:data.length,parts:[volume.cid],chunks:volume.chunks};
  const page=await createSitePackage("Альбом",[{path:"index.html",title:"Трек",html:'<video src="alt-film:0:"></video>'}],
    new Map([["index.html",[track]]]));
  const {mergeVolumes}=await import("./film");
  const ids=volume.chunks.map(c=>c.toString());
  const full=(await volume.car()).slice().buffer;
  batch.mockRejectedValueOnce(Error("Нет маршрута")).mockResolvedValueOnce([page.car.slice().buffer])
    .mockResolvedValueOnce([await mergeVolumes([full],name,[ids[0]])]);
  for(let i=0;i<4;i++)batch.mockRejectedValueOnce(Error("Обрыв"));
  batch.mockResolvedValueOnce([await mergeVolumes([full],name,[ids[1]])]);
  const transfer={music:true,limited:()=>true,before:vi.fn(),retryBlock:vi.fn(),received:vi.fn(),verified:vi.fn()};
  const plan=await fetchMovie(page.root,profile,new AbortController().signal,transfer);
  expect(await plan.parts.get(name)!()).toEqual(new Uint8Array(full));
  expect(transfer.retryBlock.mock.calls).toEqual([[0],[0],[1],[2],[3]]);
  expect(transfer.received.mock.calls).toEqual([[262144,262144],[1,262145]]);
  const calls=batch.mock.calls.map(([, [row]])=>row);
  expect(calls.every(r=>r.profile===profile&&r.cid===page.root)).toBe(true);
  expect(calls.slice(2).map(r=>r.select)).toEqual([[ids[0]],...Array(5).fill([ids[1]])]);
});

it("AltWave отклоняет повреждённый блок без повтора и ограничивает ожидание индекса",async()=>{
  const transfer={music:true,limited:()=>true,before:vi.fn(),retryBlock:vi.fn(),received:vi.fn(),verified:vi.fn()};
  batch.mockResolvedValueOnce([song.car.slice().buffer]).mockResolvedValueOnce([(await parts[1].car()).slice().buffer]);
  const plan=await fetchMovie(song.root,"fast",new AbortController().signal,transfer);
  await expect(plan.parts.get(first)!()).rejects.toThrow();
  expect(transfer.received).not.toHaveBeenCalled();
  expect(transfer.retryBlock).not.toHaveBeenCalled();
  batch.mockRejectedValue(Error("Обрыв"));
  await expect(fetchMovie(song.root,"anon",new AbortController().signal,transfer)).rejects.toThrow("оглавление");
  expect(transfer.retryBlock).toHaveBeenCalledTimes(musicRetries);
  expect(batch).toHaveBeenCalledTimes(3+musicRetries);
});

it("после обрыва плеер AltWave возобновляет запрос или останавливается сразу при закрытии",async()=>{
  const ctrl=new AbortController();
  batch.mockResolvedValueOnce([song.car.slice().buffer]);
  for(let i=0;i<4;i++)batch.mockRejectedValueOnce(Error("Обрыв"));
  batch.mockResolvedValueOnce([(await parts[0].car()).slice().buffer]).mockRejectedValue(Error("Обрыв"));
  const {loadMedia}=await watchMovie(song.root,"anon",ctrl.signal);
  vi.useFakeTimers();
  try{
    const read=()=>loadMedia.film!.file(0,()=>!ctrl.signal.aborted).read(0,1);
    const played=read();
    await vi.advanceTimersByTimeAsync(9001);
    expect(await played).toEqual(new Uint8Array([97]));
    const stopped=expect(read()).rejects.toMatchObject({name:"AbortError"});
    await vi.advanceTimersByTimeAsync(250);
    ctrl.abort();
    await stopped;
    expect(vi.getTimerCount()).toBe(0);
    expect(batch).toHaveBeenCalledTimes(7);
  }finally{vi.useRealTimers();}
});

it.each(["fast","anon"] as const)("видео %s переживает 16 секунд без связи и повторяет только текущие CID",async profile=>{
  const ctrl=new AbortController();
  const bytes=(await parts[0].car()).slice().buffer;
  batch.mockResolvedValueOnce([index]);
  const {loadMedia}=await watchMovie(root,profile,ctrl.signal);
  const read=()=>loadMedia.film!.file(0,()=>!ctrl.signal.aborted).read(0,1);
  vi.useFakeTimers();
  try{
    batch.mockRejectedValue(Error("Обрыв"));
    const pending=read();
    await vi.advanceTimersByTimeAsync(16000);
    batch.mockResolvedValue([bytes]);
    await vi.advanceTimersByTimeAsync(3000);
    expect(await pending).toEqual(new Uint8Array([97]));
    const requests=batch.mock.calls.slice(1).map(([, [row]])=>row);
    expect(requests.length).toBeGreaterThan(3);
    for(const row of requests){
      expect(row).toEqual(requests[0]);
      expect(row).toMatchObject({cid:root,volume:first,profile});
      expect(row.movieLink??row.mediaIndex).toBeUndefined();
    }
    batch.mockResolvedValue([new ArrayBuffer(7)]);
    const before=batch.mock.calls.length;
    await expect(read()).rejects.toThrow();
    expect(batch).toHaveBeenCalledTimes(before+1);
    batch.mockRejectedValue(Error("Обрыв"));
    const cancelled=expect(read()).rejects.toMatchObject({name:"AbortError"});
    await vi.advanceTimersByTimeAsync(250);
    ctrl.abort();
    await cancelled;
    expect(vi.getTimerCount()).toBe(0);
  }finally{vi.useRealTimers();}
});

it("недоступное HD быстро освобождает чтение для базовой дорожки",async()=>{
  batch.mockResolvedValueOnce([index]).mockRejectedValue(Error("Обрыв HD"));
  const {loadMedia}=await watchMovie(root,"fast",new AbortController().signal);
  vi.useFakeTimers();
  try{
    const pending=expect(loadMedia.film!.file(1,()=>true).read(0,1)).rejects.toThrow("Обрыв HD");
    await vi.advanceTimersByTimeAsync(901);
    await pending;
    expect(batch).toHaveBeenCalledTimes(4);
    expect(vi.getTimerCount()).toBe(0);
  }finally{vi.useRealTimers();}
});

it("не опрашивает недоступный источник бесконечно",async()=>{
  batch.mockResolvedValueOnce([index]).mockRejectedValue(Error("Обрыв"));
  const {loadMedia}=await watchMovie(root,"fast",new AbortController().signal);
  vi.useFakeTimers();
  try{
    const pending=expect(loadMedia.film!.file(0,()=>true).read(0,1)).rejects.toThrow("Обрыв");
    await vi.runAllTimersAsync();
    await pending;
    expect(batch).toHaveBeenCalledTimes(2+playbackRetries);
    expect(vi.getTimerCount()).toBe(0);
  }finally{vi.useRealTimers();}
});

it("возврат сети пробуждает ожидание один раз, даже при длинной задержке",async()=>{
  const events=new EventTarget();
  vi.stubGlobal("addEventListener",events.addEventListener.bind(events));
  vi.stubGlobal("removeEventListener",events.removeEventListener.bind(events));
  vi.useFakeTimers();
  try{
    const ctrl=new AbortController();
    const waiting=waitForMusic(11,ctrl.signal);
    events.dispatchEvent(new Event("online"));
    await waiting;
    expect(vi.getTimerCount()).toBe(0);
    ctrl.abort();
    expect(()=>waitForMusic(0,ctrl.signal)).toThrow();
  }finally{vi.unstubAllGlobals();vi.useRealTimers();}
});

it.each(["fast","anon"] as const)("AltWave %s не повторяет разрешение на обновление карточек",async profile=>{
  batch.mockRejectedValueOnce(Error("Обрыв")).mockResolvedValueOnce([song.car.slice().buffer]);
  vi.useFakeTimers();
  try{
    const loading=watchMovie(song.root,profile,new AbortController().signal,true,true);
    await vi.advanceTimersByTimeAsync(610);
    expect((await loading).cid).toBe(song.root);
    const [clicked,retry]=batch.mock.calls.map(([, [row]])=>row);
    expect(clicked.mediaIndex||clicked.movieLink).toBeTruthy();
    expect(retry).toMatchObject({cid:song.root,profile});
    expect(retry.mediaIndex).toBeUndefined();
    expect(retry.movieLink).toBeUndefined();
  }finally{vi.useRealTimers();}
});
