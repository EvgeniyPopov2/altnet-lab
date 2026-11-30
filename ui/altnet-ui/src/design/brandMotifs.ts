export const motifs = [
  { id: "fold", label: "Сгиб", detail: "Две плоскости сложенной бумаги" },
  { id: "callsign", label: "Позывные", detail: "Свой знак для каждой беседы" },
  { id: "air", label: "Эфир", detail: "Контуры радиоволн" },
] as const;

export type BrandMotif = typeof motifs[number]["id"];
export type BrandStyle = BrandMotif | "altnet";
export type RoomContext = { id: string; title: string };
export const motifPreference = "altnet.designReview.motif.v1";

export function readMotif(value: unknown): BrandMotif | undefined {
  return motifs.find(item => item.id === value)?.id;
}

export function readBrandStyle(value: unknown): BrandStyle | undefined {
  return value === "altnet" ? value : readMotif(value);
}

// У каждого демонстрационного пространства своя эмблема из фиксированного набора.
// Имя участника, ключ профиля и сетевой адрес в выборе знака не участвуют.
const plates = {
  air: { paper: "#def39d", ink: "#23382d", tint: "#87b486", glyph: "M8 27 31 9 57 15 46 22 32 19 18 30ZM8 37 29 24 48 28 37 35 28 32 17 40ZM13 46 27 37 37 41 24 51Z" },
  maya: { paper: "#ffb691", ink: "#4a2933", tint: "#e6736a", glyph: "M32 6 57 30 35 55 16 44 38 25 33 20 12 39 6 31Z" },
  leo: { paper: "#acd9eb", ink: "#1b3c50", tint: "#77a3cf", glyph: "M9 40 27 12 37 12 19 40ZM22 48 43 15 53 15 32 48ZM36 50 51 27 58 32 47 50Z" },
  walk: { paper: "#b4dbb7", ink: "#243d3b", tint: "#66a791", glyph: "M5 47 24 14 35 33 42 21 59 50 46 50 42 42 36 51 24 32 16 47Z" },
  sonya: { paper: "#e5bbec", ink: "#49284e", tint: "#bb8fae", glyph: "M31 6 39 23 57 29 41 38 34 58 25 40 7 32 24 24Z" },
  "studio-main": { paper: "#f9d79d", ink: "#493329", tint: "#cca06a", glyph: "M10 18 20 14 26 34 32 10 39 12 44 33 49 15 57 20 47 50 37 51 32 33 26 52 18 49Z" },
  "studio-notes": { paper: "#b4dfea", ink: "#233648", tint: "#7795bc", glyph: "M10 42 32 8 53 41 41 40 32 25 22 41ZM13 47 51 47 46 54 17 54Z" },
  "studio-library": { paper: "#dfceb6", ink: "#483b3b", tint: "#b7a187", glyph: "M9 13 30 21 30 52 9 44ZM34 21 55 13 55 44 34 52Z" },
  mail: { paper: "#d6c5ed", ink: "#382e53", tint: "#aca2d8", glyph: "M7 16 57 16 32 36ZM8 23 29 40 35 40 56 23 56 48 8 48Z" },
  me: { paper: "#cae4b2", ink: "#283d3b", tint: "#86a478", glyph: "M9 40 26 15 39 15 24 42ZM26 46 44 18 55 24 36 51Z" },
};
export function roomPlate(id: string) {
  return Object.hasOwn(plates, id) ? plates[id as keyof typeof plates] : plates.air;
}
