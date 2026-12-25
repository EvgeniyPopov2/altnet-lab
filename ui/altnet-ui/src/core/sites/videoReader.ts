import {
  CustomSource, EncodedAudioPacketSource, EncodedPacketSink, EncodedVideoPacketSource,
  Input, MP4, Mp4OutputFormat, NullTarget, Output, WEBM, WebMOutputFormat,
} from "mediabunny";
import { StreamQuality, type Playback } from "./streamQuality";
import type { VideoFile } from "./ipfsSitePackage";

export type VideoPart = {
  mime: string;
  duration: number;
  start: number;
  end: number;
  bytes: Uint8Array;
  levels?: number[];
  quality?: number;
  music?:boolean;
  soundCount?:number;
  subtitleCount?:number;
  cues?:{start:number;end:number;text:string}[];
};
export type VideoReader = {
  height: number;
  duration: number;
  mime: string;
  part: (time: number, quality?: number, playback?: Playback) => Promise<VideoPart>;
  dispose: () => void;
};

// Только проверенные байты одного вложения. Не принимаем URL, плейлисты
// или ссылки на дополнительные дорожки из внешних файлов.
export async function videoReader(file: VideoFile, wholeClip=false, soundIndex=0, expectedAudio?:number): Promise<VideoReader | null> {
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
    if (!duration || !Number.isFinite(duration) || duration < (wholeClip?0.001:2) || duration > (wholeClip?9:86400)) return unsupported();
    const video = await input.getPrimaryVideoTrack();
    const sounds=wholeClip?await input.getAudioTracks():[];
    if(wholeClip&&(expectedAudio!==undefined&&sounds.length!==expectedAudio||sounds.length>4||
        soundIndex<0||soundIndex>=Math.max(1,sounds.length)))return unsupported();
    const audio = wholeClip?sounds[soundIndex]:await input.getPrimaryAudioTrack();
    if (!video) {
      if(!webm||!audio||await audio.getCodec()!=="opus"||(await input.getAudioTracks()).length!==1)return unsupported();
      const mime='audio/webm; codecs="opus"';
      const config=await audio.getDecoderConfig();
      if(!config||config.numberOfChannels>2||config.sampleRate!==48000)return unsupported();
      const packets=new EncodedPacketSink(audio);
      return {height:0,duration,mime,dispose:()=>input.dispose(),async part(time){
        if(!Number.isFinite(time)||time<0||time>=duration||input.disposed)throw Error();
        // Отдельный хвост короче пакета Opus не будет запрошен MSE.
        // Включаем его в последний фрагмент, в том числе при перемотке в хвост.
        const start=wholeClip?0:Math.floor(time/8)*8;
        const offset=start>0&&duration<=start+.02?start-8:start;
        const end=duration<=offset+8.02?duration:offset+8;
        let sample=await packets.getPacket(offset)??await packets.getFirstPacket();
        if(!sample||Math.abs(sample.timestamp-offset)>.12)throw Error();
        const pieces:Uint8Array[]=[];
        let size=0;
        function collect(data:Uint8Array){
          if((size+=data.length)>1024*1024)throw Error();
          pieces.push(data);
        }
        const dest=new Output({format:new WebMOutputFormat({appendOnly:true,onEbmlHeader:collect,
          onSegmentHeader:collect,onCluster:collect}),target:new NullTarget()});
        const source=new EncodedAudioPacketSource("opus");
        dest.addAudioTrack(source);
        await dest.start();
        try{
          let until=offset;
          for(let n=0;sample&&sample.timestamp<end-.001;n++){
            if(n>=4000||input.disposed||sample.data.length>8192)throw Error();
            until=sample.timestamp+sample.duration;
            await source.add(sample.clone({timestamp:Math.max(0,sample.timestamp-offset)}),{decoderConfig:config!});
            sample=await packets.getNextPacket(sample);
          }
          if(Math.abs(until-end)>.12)throw Error();
          await dest.finalize();
        }catch(e){await dest.cancel().catch(()=>{});throw e;}
        const bytes=new Uint8Array(size);
        let i=0;
        for(const piece of pieces){bytes.set(piece,i);i+=piece.length;}
        return {mime,start:offset,end,duration,bytes,music:true};
      }};
    }
    const vc = await video.getCodec(), vd = await video.getDecoderConfig();
    const ac = await audio?.getCodec(), ad = await audio?.getDecoderConfig();
    if (!vc || !vd || (audio && (!ac || !ad))) return unsupported();
    const codecs = [await video.getCodecParameterString(), ...(audio ? [await audio.getCodecParameterString()] : [])];
    if (codecs.some(c => !c || !/^[a-z0-9.-]{1,80}$/i.test(c))) return unsupported();
    // Размер кадра меняет уровень vp09. Для WebM с профилем 0 и 8 битами
    // MSE принимает общий идентификатор vp9. Конфигурацию потока сохраняем.
    if(webm && vc==="vp9" && /^vp09\.00\.\d{2}\.08(?:\.01\.02\.02\.02\.00)?$/.test(codecs[0]!))codecs[0]="vp9";
    const mime = 'video/' + file.container + '; codecs="' + codecs.join(",") + '"';
    const frames = new EncodedPacketSink(video);
    const sound = audio && new EncodedPacketSink(audio);
    const rotation = await video.getRotation();
    const codec = vc, config = vd;
    const length = duration;
    let lastEnd = -1;

    async function part(time: number, _quality?:number, playback?:Playback): Promise<VideoPart> {
      if (!Number.isFinite(time) || time < 0 || time >= length || input.disposed) throw new Error("Видео закрыто или позиция недоступна.");
      // Только при последовательном воспроизведении объединяем соседние блоки.
      // Индекс, старт и переход к другой позиции не ждут опережающего чтения.
      const ahead=playback ? Math.min(4,playback.reserve/2) : 6;
      file.planRead?.(Math.abs(time - lastEnd) < 0.08 ? (file.size / length) * ahead : 0);
      lastEnd = -1;
      const key = await frames.getKeyPacket(time + 0.0001) ?? await frames.getFirstKeyPacket();
      if (!key || key.timestamp > time + 1) throw new Error("Нет опорного кадра.");
      const start = Math.max(0, key.timestamp);
      // Собираем короткую группу вплоть до следующей независимой точки входа.
      // Дорожки не декодируются и не сжимаются повторно.
      let next = wholeClip ? null : await frames.getNextKeyPacket(key, { metadataOnly: true });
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

export async function adaptiveReader(film:NonNullable<import("./ipfsSitePackage").MediaLoader["film"]>, active:()=>boolean):Promise<VideoReader> {
  const sources=new Map<number,VideoReader>();
  const rates=film.tracks.map(t=>t.size/t.duration);
  const levels=film.tracks.map(t=>t.height);
  const selector=new StreamQuality(rates);
  let current=0, closed=false, previousEnd=-1;
  const alive=()=>!closed && active();
  const dispose=()=>{closed=true; for(const r of sources.values()) r.dispose(); sources.clear();};
  async function get(i:number) {
    const cached=sources.get(i);
    if(cached)return cached;
    // Считаем проверенные байты сети, а не размер маленького чтения из кэша декодера.
    const file=film.file(i,alive,(bytes,seconds)=>{
      selector.sample(bytes,seconds);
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
  return {...first,dispose,async part(time, quality=-1, playback={rate:1,reserve:0,stalled:false}){
    const start=performance.now();
    const continuous=previousEnd<0 || Math.abs(time-previousEnd)<0.05;
    const auto=selector.select(playback,continuous);
    const requested=Number.isInteger(quality)&&quality>=0&&quality<levels.length ? quality : auto;
    selector.begin(requested);
    let use=requested;
    const read=async(i:number)=>(await get(i)).part(Math.min(time,film.tracks[i].duration-0.001),i,playback);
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
    selector.finish(use,part.end-part.start,elapsed,playback.rate,use!==requested,playback.reserve);
    current=use;
    previousEnd=part.end;
    return {...part,levels,quality:current};
  }};
}
