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
};
export type VideoReader = {
  part: (time: number) => Promise<VideoPart>;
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

    async function part(time: number): Promise<VideoPart> {
      if (!Number.isFinite(time) || time < 0 || time >= length || input.disposed) throw new Error("Видео закрыто или позиция недоступна.");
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
      return { mime, duration: length, start, end, bytes };
    }
    return { part, dispose: () => input.dispose() };
  } catch (error) {
    input.dispose();
    throw error;
  }
}
