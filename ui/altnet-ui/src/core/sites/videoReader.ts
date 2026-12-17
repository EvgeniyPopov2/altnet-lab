import {
  CustomSource, EncodedAudioPacketSource, EncodedPacketSink, EncodedVideoPacketSource,
  Input, MP4, Mp4OutputFormat, NullTarget, Output, WEBM, WebMOutputFormat,
} from "mediabunny";
import type { VideoFile } from "./ipfsSitePackage";

export type VideoPart = {
  mime: string;
  duration: number;
  start: number;
  end: number;
  bytes: Uint8Array;
  levels?: number[];
  quality?: number;
};
export type VideoReader = {
  height: number;
  duration: number;
  mime: string;
  part: (time: number, quality?: number) => Promise<VideoPart>;
  dispose: () => void;
};

// Только проверенные байты одного вложения. Не принимаем URL, плейлисты
// или ссылки на дополнительные дорожки из внешних файлов.
export async function videoReader(file: VideoFile): Promise<VideoReader | null> {
  const webm = file.container === "webm";
  const input = new Input({
    formats: [webm ? WEBM : MP4],
    source: new CustomSource({
      getSize: () => file.size, read: file.read, maxCacheSize: 1024 * 1024, prefetchProfile: "none",
    }),
  });
  const unsupported = () => { input.dispose(); return null; };
  try {
    const duration = await input.getDurationFromMetadata();
    if (!duration || !Number.isFinite(duration) || duration < 2 || duration > 86400) return unsupported();
    const video = await input.getPrimaryVideoTrack();
    if (!video) return unsupported();
    const audio = await input.getPrimaryAudioTrack();
    const vc = await video.getCodec(), vd = await video.getDecoderConfig();
    const ac = await audio?.getCodec(), ad = await audio?.getDecoderConfig();
    if (!vc || !vd || (audio && (!ac || !ad))) return unsupported();
    const codecs = [await video.getCodecParameterString(), ...(audio ? [await audio.getCodecParameterString()] : [])];
    if (codecs.some(c => !c || !/^[a-z0-9.-]{1,80}$/i.test(c))) return unsupported();
    const mime = 'video/' + file.container + '; codecs="' + codecs.join(",") + '"';
    const frames = new EncodedPacketSink(video);
    const sound = audio && new EncodedPacketSink(audio);
    const rotation = await video.getRotation();
    const codec = vc, config = vd;
    const length = duration;
    let lastEnd = -1;

    async function part(time: number): Promise<VideoPart> {
      if (!Number.isFinite(time) || time < 0 || time >= length || input.disposed) throw new Error("Видео закрыто или позиция недоступна.");
      // Только при последовательном воспроизведении объединяем соседние блоки.
      // Индекс, старт и переход к другой позиции не ждут опережающего чтения.
      file.planRead?.(Math.abs(time - lastEnd) < 0.08 ? (file.size / length) * 6 : 0);
      lastEnd = -1;
      const key = await frames.getKeyPacket(time + 0.0001) ?? await frames.getFirstKeyPacket();
      if (!key || key.timestamp > time + 1) throw new Error("Нет опорного кадра.");
      const start = Math.max(0, key.timestamp);
      // Собираем короткую группу вплоть до следующей независимой точки входа.
      // Дорожки не декодируются и не сжимаются повторно.
      let next = await frames.getNextKeyPacket(key, { metadataOnly: true });
      for (let i = 0; next && next.timestamp < start + 1.8 && i < 120; i++)
        next = await frames.getNextKeyPacket(next, { metadataOnly: true });
      const end = next ? Math.min(length, next.timestamp) : length;
      if (!(end > start) || end <= time) throw new Error("Неверная граница видео.");
      const pieces: Uint8Array[] = [];
      let size = 0;
      function collect(data: Uint8Array) {
        size += data.length;
        if (size > file.size + 1024 * 1024) throw new Error("Слишком большой фрагмент.");
        pieces.push(data);
      }
      const format = webm ? new WebMOutputFormat({
        appendOnly: true, onEbmlHeader: collect, onSegmentHeader: collect, onCluster: collect,
      }) : new Mp4OutputFormat({
        fastStart: "fragmented", onFtyp: collect, onMoov: collect, onMoof: collect, onMdat: collect,
      });
      const output = new Output({ format, target: new NullTarget() });
      const v = new EncodedVideoPacketSource(codec);
      const a = ac && new EncodedAudioPacketSource(ac);
      output.addVideoTrack(v, { rotation });
      if (a) output.addAudioTrack(a);
      await output.start();
      try {
        let frame: typeof key | null = key;
        let sample = sound && (await sound.getPacket(start) ?? await sound.getFirstPacket());
        for (let n = 0; frame || sample; n++) {
          if (n >= 10000 || input.disposed) throw new Error("Чтение фрагмента остановлено.");
          if (frame && (!sample || frame.timestamp <= sample.timestamp)) {
            await v.add(frame.clone({timestamp: Math.max(0, frame.timestamp - start)}), { decoderConfig: config });
            frame = await frames.getNextPacket(frame);
            if (frame?.type === "key" && frame.timestamp >= end - 0.00001) frame = null;
          } else if (sample && a && sound && ad) {
            if (sample.timestamp >= end) { sample = null; continue; }
            if (sample.timestamp >= start || start < 0.05)
              await a.add(sample.clone({timestamp: Math.max(0, sample.timestamp - start)}), { decoderConfig: ad });
            sample = await sound.getNextPacket(sample);
          } else break;
        }
        await output.finalize();
      } catch (error) {
        await output.cancel().catch(() => {});
        throw error;
      }
      if (!size) throw new Error("Нет данных для воспроизведения.");
      const bytes = new Uint8Array(size);
      let offset = 0;
      for (const piece of pieces) { bytes.set(piece, offset); offset += piece.length; }
      lastEnd = end;
      return { mime, duration: length, start, end, bytes };
    }
    return { height:await video.getDisplayHeight(), duration:length, mime, part, dispose: () => input.dispose() };
  } catch (error) {
    input.dispose();
    throw error;
  }
}

export function chooseLevel(rates:number[], speed:number, current:number, late:boolean) {
  if (late) return Math.max(0,current-1);
  if (!(speed>0)) return current;
  if (speed<rates[current]*1.12) return Math.max(0,current-1);
  return current+1<rates.length && speed>rates[current+1]*1.5 ? current+1 : current;
}

export async function adaptiveReader(film:NonNullable<import("./ipfsSitePackage").MediaLoader["film"]>, active:()=>boolean):Promise<VideoReader> {
  const sources=new Map<number,VideoReader>();
  const rates=film.tracks.map(t=>t.size/t.duration);
  const levels=film.tracks.map(t=>t.height);
  let speed=0, current=0, next=0, closed=false, stable=0, previousEnd=-1;
  const alive=()=>!closed && active();
  const dispose=()=>{closed=true; for(const r of sources.values()) r.dispose(); sources.clear();};
  async function get(i:number) {
    const cached=sources.get(i);
    if(cached)return cached;
    // Считаем проверенные байты сети, а не размер маленького чтения из кэша декодера.
    const file=film.file(i,alive,(bytes,seconds)=>{
      if(bytes<16384)return;
      const measured=Math.min(rates.at(-1)!*4,bytes/seconds);
      speed=speed ? speed*0.55+measured*0.45 : measured;
    });
    const r=await videoReader(file);
    const spec=film.tracks[i];
    if(!r || !alive() || Math.abs(r.duration-spec.duration)>0.25 || r.height!==spec.height ||
       (sources.size && r.mime!==sources.values().next().value!.mime)) {
      r?.dispose();
      throw new Error("Варианты видео несовместимы.");
    }
    sources.set(i,r);
    return r;
  }
  let first: VideoReader;
  try {first=await get(0);} catch(e){dispose();throw e;}
  return {...first,dispose,async part(time, quality=-1){
    const start=performance.now();
    const requested=Number.isInteger(quality)&&quality>=0&&quality<levels.length ? quality : next;
    let use=requested;
    const read=async(i:number)=>(await get(i)).part(Math.min(time,film.tracks[i].duration-0.001));
    let part:VideoPart;
    try{part=await read(use);}
    catch(e){
      if(!alive() || use===0)throw e;
      use=0;
      part=await read(use);
    }
    // Не перекрываем уже декодированные кадры, если сетки ключевых кадров расходятся.
    if(use!==current && Math.abs(time-previousEnd)<0.05 && Math.abs(previousEnd-part.start)>0.08 && time<film.tracks[current].duration) {
      use=current;
      part=await read(use);
    }
    if(!alive())throw new Error("Просмотр завершён.");
    const elapsed=(performance.now()-start)/1000;
    const span=part.end-part.start;
    const slow=elapsed>span*0.8;
    stable=slow?0:stable+1;
    current=use;
    previousEnd=part.end;
    const target=chooseLevel(rates,speed || (elapsed<span*0.25?Infinity:0),current,slow);
    next=target>current && stable<2 ? current : target;
    if(next!==current)stable=0;
    return {...part,levels,quality:current};
  }};
}
