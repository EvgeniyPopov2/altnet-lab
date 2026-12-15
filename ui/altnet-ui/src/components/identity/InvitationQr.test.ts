import { expect, it } from "vitest";
import { create } from "qrcode";
import jsQR from "jsqr";
import { invitationParts, readInvitationPart } from "../../core/identity/invitationQr";

function fromQr(value:string) {
  const modules=create(value,{errorCorrectionLevel:"M"}).modules;
  const scale=5, side=(modules.size+8)*scale;
  const data=new Uint8ClampedArray(4*side*side);
  for (let y=0;y<side;y++) for (let x=0;x<side;x++) {
    const row=Math.floor(y/scale)-4, col=Math.floor(x/scale)-4;
    const dark=row>=0 && col>=0 && row<modules.size && col<modules.size && modules.get(row,col);
    const start=4*(y*side+x);
    data.fill(dark?0:255,start,start+3); data[start+3]=255;
  }
  return jsQR(data,side,side)?.data;
}
it("reads one local QR and assembles multipart invitations in scan order independently",async()=>{
  const join="alt://join/v2/"+"abCDef0123456789_-".repeat(64);
  const codes=await invitationParts(join);
  expect(codes).toHaveLength(1);
  expect(fromQr(codes[0])).toBe(join);
  expect(fromQr((await invitationParts("alt://short"))[0])).toBe("alt://short");
  const bytes=crypto.getRandomValues(new Uint8Array(850));
  const value="alt://contact/v1/"+Array.from(bytes,b=>b.toString(16).padStart(2,"0")).join("");
  const parts=await invitationParts(value);
  expect(parts.length).toBeGreaterThan(1);
  const first=await readInvitationPart(fromQr(parts[1])!,null);
  expect(first.scan?.chunks.size).toBe(1);
  const mixed=parts[0].replace(/^ALTNET-QR1:./,m=>m.slice(0,-1)+(m.endsWith("a")?"b":"a"));
  await expect(readInvitationPart(mixed,first.scan)).rejects.toThrow();
  let result=first;
  for(const part of parts.filter((_,i)=>i!==1).reverse()) result=await readInvitationPart(fromQr(part)!,result.scan);
  expect(result.value).toBe(value);
});

it("читает приглашение через Tor одним QR-кодом",async()=>{
  const link="alt://join/v3/"+"abCDef0123456789_-".repeat(64);
  const parts=await invitationParts(link);
  expect(parts).toHaveLength(1);
  expect(fromQr(parts[0])).toBe(link);
});
