import {describe,expect,it} from "vitest";
import type {MailStatus,MailPeer} from "../security/panelPolicy";
import {deviceState} from "./deviceState";

const now=1234;
const peer:MailPeer={issuer:"self",device:"second",own:true,state:"synced",expires:now+60,lastSeen:now,jobs:[]};
const status:MailStatus={phase:"listening",transport:"obfs4",peers:[peer]};

describe("Подтверждение обмена между своими устройствами",()=>{
  it("различает ожидание состояния и выключенный обмен",()=>{
    expect(deviceState(undefined,undefined,now)).toBe("checking");
    expect(deviceState(null,undefined,now)).toBe("off");
    expect(deviceState(status,{...peer,own:false},now)).toBe("off");
    expect(deviceState(status,undefined,now)).toBe("off");
  });
  it("готовый мост сам по себе не подтверждает синхронизацию",()=>{
    expect(deviceState(status,{...peer,state:"connecting"},now)).toBe("waiting");
    expect(deviceState(status,{...peer,state:"sending"},now)).toBe("sending");
    expect(deviceState(status,peer,now)).toBe("synced");
    for(const phase of ["starting","bridge","policy","idle"])
      expect(deviceState({...status,phase},peer,now)).toBe("bridge");
  });
  it("старый ответ, другое время и истёкшее разрешение не дают зелёного индикатора",()=>{
    for(const lastSeen of [undefined,0,now+1,now-36])
      expect(deviceState(status,{...peer,lastSeen},now)).toBe("waiting");
    expect(deviceState(status,{...peer,expires:now},now)).toBe("invalid");
    expect(deviceState(status,{...peer,state:"invalid"},now)).toBe("invalid");
  });
  it("не скрывает ошибки и конфликты за успешной связью",()=>{
    expect(deviceState(status,{...peer,review:1},now)).toBe("review");
    expect(deviceState(status,{...peer,review:1,state:"error"},now)).toBe("error");
    expect(deviceState({...status,phase:"retry"},peer,now)).toBe("synced");
    expect(deviceState({...status,phase:"retry",transport:null},peer,now)).toBe("bridge");
  });
});
