import {describe,it,expect} from "vitest";
import {createEnrollment,approveEnrollment,createAccount,finishEnrollment} from "./account";
import {deviceQrParts,readDevicePart,type PairingStep} from "./devicePairingQr";
import type {Scan} from "./invitationQr";

const password="Pairing QR test 846AB password";
async function scanFrames(value:string,step:PairingStep) {
  const parts=await deviceQrParts(value,step);
  let scan:Scan|null=null;
  for(const frame of parts.reverse()) {
    const next=await readDevicePart(frame,scan,step);
    if(next.value)return next.value;
    scan=next.scan;
    expect((await readDevicePart(frame,scan,step)).scan?.chunks.size).toEqual(scan!.chunks.size);
  }
  throw Error("Нет результата");
}
describe("Подключение по QR",()=>{
  it("собирает два зашифрованных документа в обратном порядке, отдельно проверяет код и отпечаток",async()=>{
    const a=await createAccount({password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Основное"});
    const q=await createEnrollment({password,deviceName:"Новое"});
    for(const text of [q.pending,q.pairingCode,"alt-enroll-v1.dummy",q.request+"!"])
      await expect(deviceQrParts(text,"request")).rejects.toThrow();
    const request=await scanFrames(q.request,"request");
    expect(request).toBe(q.request);
    await expect(approveEnrollment(a.session,request,"f".repeat(64))).rejects.toThrow();
    const reply=await approveEnrollment(a.session,request,q.pairingCode);
    const answer=await scanFrames(reply.response,"response");
    expect(answer).toBe(reply.response);
    await expect(finishEnrollment(q.pending,password,answer,"c".repeat(64))).rejects.toThrow();
    const result=await finishEnrollment(q.pending,password,answer,a.session.personas.fast.id);
    expect(result.session.personas.fast.id).toBe(a.session.personas.fast.id);
    expect(result.session.deviceIds.fast).not.toBe(a.session.deviceIds.fast);
  },30000);
  it("отсекает чужой набор, неверный этап, подмену части и прямой текст",async()=>{
    const q=await createEnrollment({password,deviceName:"Новое"});
    const parts=await deviceQrParts(q.request,"request");
    expect(parts.length).toBeGreaterThan(1);
    const {scan}=await readDevicePart(parts[0],null,"request");
    await expect(readDevicePart(q.request,null,"request")).rejects.toThrow();
    await expect(readDevicePart(parts[0],null,"response")).rejects.toThrow();
    await expect(readDevicePart(parts[1].replace(/:request:./,":request:xx"),scan,"request")).rejects.toThrow();
    const bad=parts[0].slice(0,-1)+(parts[0].endsWith("x")?"y":"x");
    await expect(readDevicePart(bad,scan,"request")).rejects.toThrow();
    let state:Scan|null=null;
    for(const frame of parts.slice(1))state=(await readDevicePart(frame,state,"request")).scan;
    await expect(readDevicePart(bad,state,"request")).rejects.toThrow();
    expect((await readDevicePart(parts[0],state,"request")).value).toBe(q.request);
  },30000);
});
