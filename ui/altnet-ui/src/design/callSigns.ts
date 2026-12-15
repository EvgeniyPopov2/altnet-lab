import { createContext } from "react";
import { roomPlate } from "./brandMotifs";
import {glyphLabels,colorLabels} from "./signLabels";

// Код рисунка и код палитры независимы. В хранилище попадают только эти коды.
export const signShapes = {
  cascade: { label: glyphLabels.cascade, path: roomPlate("air").glyph },
  ridge: { label: glyphLabels.ridge, path: roomPlate("walk").glyph },
  wave: { label: glyphLabels.wave, path: roomPlate("studio-main").glyph },
  beacon: { label: glyphLabels.beacon, path: roomPlate("studio-notes").glyph },
  book: { label: glyphLabels.book, path: roomPlate("studio-library").glyph },
  comet: { label: glyphLabels.comet, path: "M5 50 33 17 39 15 12 50ZM19 53 39 28 48 29 29 51ZM28 26l11-13 2-8 7 7 10 1-4 8 1 10-10-2-7 4-1-9Z" },
};

function palette(label: string, from: string) {
  const { paper, ink, tint } = roomPlate(from);
  return { label, paper, ink, tint };
}
export const signPalettes = {
  lime: palette(colorLabels.lime, "air"), fern: palette(colorLabels.fern, "walk"),
  amber: palette(colorLabels.amber, "studio-main"), frost: palette(colorLabels.frost, "studio-notes"),
  linen: palette(colorLabels.linen, "studio-library"), coral: palette(colorLabels.coral, "maya"),
};

export type CallSign = { glyph: keyof typeof signShapes; palette: keyof typeof signPalettes };
export const defaultCallSigns = {
  air: { glyph: "cascade", palette: "lime" },
  walk: { glyph: "ridge", palette: "fern" },
  "studio-main": { glyph: "wave", palette: "amber" },
  "studio-notes": { glyph: "beacon", palette: "frost" },
  "studio-library": { glyph: "book", palette: "linen" },
  "north-pier": { glyph: "beacon", palette: "fern" },
  "north-map": { glyph: "ridge", palette: "frost" },
} satisfies Record<string, CallSign>;
export type SignRoom = keyof typeof defaultCallSigns;
export type SignOverrides = Partial<Record<SignRoom, CallSign>>;

export function isSignRoom(id: string): id is SignRoom {
  return Object.hasOwn(defaultCallSigns, id);
}
export function decodeCallSign(text: string | null): CallSign | undefined {
  if (!text || text.length > 32) return;
  const fields = text.split("/");
  if (fields.length !== 2 || !Object.hasOwn(signShapes, fields[0]) || !Object.hasOwn(signPalettes, fields[1])) return;
  return { glyph: fields[0] as CallSign["glyph"], palette: fields[1] as CallSign["palette"] };
}
export function sameCallSign(a: CallSign, b: CallSign) {
  return a.glyph === b.glyph && a.palette === b.palette;
}

// Без провайдера компонент знака работает только с исходной графикой.
export const CallSignContext = createContext<{
  overrides: SignOverrides;
  apply?: (room: SignRoom, sign: CallSign) => void;
}>({ overrides: {} });
