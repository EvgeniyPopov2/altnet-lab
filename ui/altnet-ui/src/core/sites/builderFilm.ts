import type {PrivacyProfile} from "../policy/types";
import {cachedFilmIndex} from "./ipfsSiteCache";

// Привязка только для блока «Видео» при сборке CAR. Читаем локальный индекс,
// не переходим по ссылкам, не изменяем черновик или обычный HTML-экспорт.
export async function bindLibraryVideo(html:string,profile:PrivacyProfile) {
  const links=[...html.matchAll(/<video src="ipfs:\/\/(b[a-z2-7]{58})\/?" class="responsive(?: |")/g)];
  if (links.length>1) throw Error("Разместите ролики медиатеки на разных страницах сайта.");
  if (!links.length) return {html};
  const [match,root]=links[0];
  const {tracks,startBlocks}=await cachedFilmIndex(root,profile);
  const hint=startBlocks?' data-alt-head="'+startBlocks+'"':"";
  const marker=match.replace(/ipfs:\/\/[^"]+"/, 'alt-film:0:"'+hint);
  return {html:html.replace(match,marker),tracks};
}
