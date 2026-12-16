import type {FilmTrack} from "./film";
import type {PrivacyProfile} from "../policy/types";
import {cachedFilmTracks} from "./ipfsSiteCache";

// Привязка только для блока «Видео» при сборке CAR. Читаем локальный индекс,
// не переходим по ссылкам, не изменяем черновик или обычный HTML-экспорт.
export async function bindLibraryVideo(html:string,profile:PrivacyProfile) {
  const links=[...html.matchAll(/<video src="ipfs:\/\/(b[a-z2-7]{58})\/?" class="responsive(?: |")/g)];
  if (links.length>1) throw Error("Разместите ролики медиатеки на разных страницах сайта.");
  if (!links.length) return {html};
  const [match,root]=links[0];
  const tracks:FilmTrack[]=await cachedFilmTracks(root,profile);
  const marker=match.replace(/ipfs:\/\/[^"]+/, "alt-film:0:");
  return {html:html.replace(match,marker),tracks};
}
