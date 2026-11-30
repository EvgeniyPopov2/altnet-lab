import "./markMotion.css";
import { roomPlate, type BrandMotif } from "./brandMotifs";
import { useContext, type CSSProperties } from "react";
import { CallSignContext, defaultCallSigns, isSignRoom, signPalettes, signShapes, type CallSign } from "./callSigns";

type ArtProps = { motif: BrandMotif; roomId: string };

const finishes = {
  wave: "sweep", book: "sweep", beacon: "spark", comet: "spark", ridge: "prism", cascade: "prism",
} as const satisfies Record<CallSign["glyph"], string>;
const fixedFinishes: Record<string, string> = { maya: "spark", sonya: "spark", me: "prism", leo: "sweep", mail: "sweep" };

export function RoomMark({ motif, roomId, preview }: ArtProps & { preview?: CallSign }) {
  const { overrides } = useContext(CallSignContext);
  const sign = preview ?? (isSignRoom(roomId) ? overrides[roomId] ?? defaultCallSigns[roomId] : undefined);
  const original = roomPlate(roomId);
  const { paper, ink, tint } = sign ? signPalettes[sign.palette] : original;
  const glyph = sign ? signShapes[sign.glyph].path : original.glyph;
  const finish = sign ? finishes[sign.glyph] : fixedFinishes[roomId] ?? "prism";
  return <svg className="bm-mark" data-finish={motif === "callsign" ? finish : undefined} viewBox="0 0 64 64" data-room={roomId} data-glyph={sign?.glyph} data-palette={sign?.palette} aria-hidden="true" focusable="false">
    {motif === "fold" && <>
      <path d="M6 5H58L55 49 38 60 5 54Z" fill={ink}/>
      <path d="M4 3H59L48 39 34 56 3 51Z" fill={paper}/>
      <path d="M34 56 39 32 59 3 48 40Z" fill={tint}/>
      <path d="M34 56 48 40 54 46Z" fill={ink}/>
      <path d="M40 30 59 3" fill="none" stroke="#fff" strokeOpacity=".7" strokeWidth="1.4"/>
      <path d={glyph} fill={ink} transform="translate(1.5 6) scale(.7)"/>
    </>}
    {motif === "callsign" && <>
      <path d="M18 2H47L62 17V43L43 61H18L2 45V19Z" fill={paper}/>
      <path d="M19 6H45L58 19V41L41 57H20L6 43V21Z" fill={ink}/>
      <path d="M9 42 23 56M42 8 56 22" fill="none" stroke={tint} strokeWidth="2.5"/>
      <g transform="translate(5 5) scale(.84)">
        <path d={glyph} fill={paper}/>
        {finish !== "spark" && <g clipPath={`path('${glyph}')`}>
          <g className="bm-reflection">
            {finish === "sweep" ? <>
              <path d="M-17 66 18-2H27L-8 66Z" fill="#fff8dc"/>
              <path d="M-3 66 32-2H34L-1 66Z" fill="#fff" opacity=".8"/>
            </> : <>
              <path d="M-20 64 28 0 21 38 2 64Z" fill={tint}/>
              <path d="M28 0 43 0 6 47 21 38Z" fill="#fff2cd"/>
              <path d="M21 38 6 47 -5 64Z" fill="#fff"/>
            </>}
          </g>
        </g>}
      </g>
      {finish === "spark" && <g transform="translate(50 15)">
        <g className="bm-reflection">
          <path d="M-9 0 -2-2 0-10 2-2 9 0 2 2 0 10 -2 2Z" fill="#fff5d8"/>
          <path d="M5 6 7 5 8 2 9 5 12 6 9 7 8 10 7 7Z" fill={paper}/>
        </g>
      </g>}
    </>}
    {motif === "air" && <>
      <circle cx="32" cy="32" r="30" fill={ink} stroke={tint} strokeWidth="2"/>
      <g fill="none" stroke={paper} transform="rotate(-18 32 32)">
        <path d="M7 28a25 25 0 0 1 49-1M10 42a25 25 0 0 0 44 0" strokeWidth="1.4"/>
        <path d="M11 32a21 21 0 0 1 41-4M13 41a21 21 0 0 0 38 1" strokeWidth="2.3"/>
        <path d="M16 33a16 16 0 0 1 31-7" strokeWidth="1.4"/>
      </g>
      <path d={glyph} fill={paper} transform="translate(15 15) scale(.54)"/>
    </>}
  </svg>;
}

export function MotifArtwork({ motif, roomId, narrow = false }: ArtProps & { narrow?: boolean }) {
  const { overrides } = useContext(CallSignContext);
  const sign = isSignRoom(roomId) ? overrides[roomId] : undefined;
  const glyph = isSignRoom(roomId) ? signShapes[(sign ?? defaultCallSigns[roomId]).glyph].path : roomPlate(roomId).glyph;
  const colors = sign && motif === "callsign" ? signPalettes[sign.palette] : undefined;
  const style = colors ? { "--bm-face": colors.paper, "--bm-shadow": colors.ink, "--bm-edge": colors.tint, "--bm-imprint": colors.tint } as CSSProperties : undefined;
  return <svg className="bm-art" viewBox={narrow ? "18 41 275 84" : "0 0 320 172"} preserveAspectRatio={narrow ? "xMidYMid slice" : "xMidYMid meet"}
    style={style} aria-hidden="true" focusable="false">
    {motif === "fold" && <>
      <path d="m8 128 97-58 35 24 148-67-74 111-86-18-62 28Z" fill="var(--bm-shadow)"/>
      <path d="m8 120 97-58 35 24-12 26-62 28Z" fill="var(--bm-imprint)"/>
      <path d="m8 120 120-8 12-26 148-67-74 111Z" fill="var(--bm-face)"/>
      <path d="m128 112 160-93-84 80-49 24Z" fill="var(--bm-edge)"/>
      <path d="m155 123 49-24 84-80-74 111Z" fill="var(--bm-imprint)"/>
      <path d="m8 120 120-8 160-93" fill="none" stroke="var(--bm-glint)" strokeWidth=".95"/>
      <path d="m68 141 59-21M215 137l49-72" fill="none" stroke="var(--bm-edge)" strokeWidth=".7"/>
    </>}
    {motif === "callsign" && <>
      <path d="m14 122 70-78h17l-70 78zm24 0 70-78h7l-70 78zM190 121l70-77h19l-70 77zm28 0 70-77h7l-70 77z" fill="var(--bm-edge)"/>
      <path d="m64 121 66-88h69l33 32-61 78h-73z" fill="var(--bm-imprint)"/>
      <path d="m84 115 53-72h56l23 23-51 67h-59z" fill="var(--bm-face)"/>
      <path d={glyph} fill="var(--bm-shadow)" transform="translate(109 42) scale(1.42)"/>
      <path d="M37 132h39m111 8h38m16-108h33" stroke="var(--bm-edge)" strokeWidth="1.5"/>
    </>}
    {motif === "air" && <>
      <g fill="none">
        {Array.from({ length: 14 }, (_, row) => {
          const y = 47 + row * 5;
          return <path key={row} d={`M-14 ${y} C24 ${y + 22}, 65 ${y - 34}, 92 ${y - 12} S136 ${y + 59 - 4 * row}, 164 ${y + 12 - 2 * row} S205 ${y - 55 + 3 * row}, 238 ${y - 22} S287 ${y + 26}, 336 ${y - 6}`}
            stroke={row % 4 === 0 ? "var(--bm-face)" : "var(--bm-imprint)"} strokeWidth={row % 4 === 0 ? 1.8 : 1.25}/>;
        })}
      </g>
    </>}
  </svg>;
}
