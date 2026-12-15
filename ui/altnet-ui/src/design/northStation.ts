export const stationName = "Северная частота";
export const stationChannels = [
  { id: "north-pier", title: "У причала", preview: "Сбор перед выходом в эфир", speaker: "Лев", time: "10:48",
    opener: "Добро пожаловать на причал! По субботам мы выходим сюда с приёмниками. Знакомимся и договариваемся о следующем выходе." },
  { id: "north-map", title: "Карта маяков", preview: "Точки для полевой записи", speaker: "Майя", time: "10:51",
    opener: "Северный маяк лучше слышно с деревянного настила. Сюда складываем заметки о местах, откуда удаётся поймать сигнал." },
].map(channel => ({ ...channel, context: stationName + " · текстовый канал" }));

export const stationKey = "altnet.designReview.community.north.v1";
export function joinedStation() {
  try { return localStorage.getItem(stationKey) === "joined"; }
  catch { return false; }
}
