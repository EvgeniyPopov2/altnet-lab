import {describe,expect,it} from "vitest";
import {freshBook,networkBox,settings,record,findLocal,spamReason,rule} from "./external";

const first={email:"n@mail.test",imap:"imap.mail.test",smtp:"smtp.mail.test",gateway:"201::2"};
const sample={id:"draft-1",subject:"Арктика",to:"r@mail.test",text:"Экспедиция в июне",
  file:{kind:"txt",bytes:new Uint8Array([9,7]).buffer}};
describe("Внешние ящики",()=>{
  it("сохраняет прежние настройки и не отправляет историю, правила или локальные ключи на шлюз",()=>{
    const old=settings(first);
    expect(old.local).toEqual(freshBook());
    expect(old.auth).toBe("password");
    const updated={...old,clientId:"must-not-send",local:record(freshBook(),sample,false)};
    expect(networkBox(updated)).toEqual({...first,auth:"password",clientId:""});
    expect(JSON.stringify(updated)).not.toContain("bytes");
    expect(updated.local.drafts[0].fileKind).toBe("txt");
  });
  it("обновляет один черновик и удаляет его из списка при переносе в отправленные",()=>{
    const orig=record(freshBook(),sample,false);
    const changed=record(orig,{...sample,text:"Новая дата"},false);
    expect(changed.drafts).toHaveLength(1);
    expect(changed.drafts[0].text).toBe("Новая дата");
    const next=record(changed,{...sample,text:"Новая дата"},true);
    expect(next.drafts).toEqual([]);
    expect(findLocal(next.sent,"АРКТИКА")).toHaveLength(1);
    expect(findLocal(next.sent,"новая ДАТА")).toHaveLength(1);
    expect(findLocal(next.sent,"r@mail")).toHaveLength(1);
    expect(findLocal(next.sent,"снег")).toHaveLength(0);
    expect(next.sent[0]).not.toHaveProperty("file");
  });
  it("применяет разрешения отдельно для каждого ящика и оставляет ручную блокировку при выключении фильтра",()=>{
    const header={sender:"Owner@mail.test",hints:["Подозрительная тема"]};
    const defaults=freshBook().rules;
    const ok=rule(defaults,"owner@mail.test","allow");
    expect(spamReason(header,ok)).toBe("");
    expect(spamReason(header,defaults)).toBeTruthy();
    const block=rule({...ok,enabled:false},header.sender,"block");
    expect(block.allowed).toEqual([]);
    expect(spamReason(header,block)).toBeTruthy();
    expect(spamReason(header,rule(block,header.sender,"forget"))).toBe("");
  });
  it("отклоняет подмену узлов и идентификатора Gmail и Яндекса",()=>{
    for(const cfg of [
      {auth:"gmail" as const,clientId:"123-example.apps.googleusercontent.com",imap:"imap.gmail.com",smtp:"smtp.gmail.com"},
      {auth:"yandex" as const,clientId:"a".repeat(32),imap:"imap.yandex.com",smtp:"smtp.yandex.com"},
    ]){
      expect(settings({...first,...cfg}).auth).toBe(cfg.auth);
      for(const change of [{imap:"imap.mail.test"},{smtp:"smtp.mail.test"},{clientId:"invalid"}])
        expect(()=>settings({...first,...cfg,...change})).toThrow();
    }
  });
  it("привязывает OAuth к серверам конкретного провайдера",()=>{
    const domain={...first,auth:"domain" as const,clientId:"sample"};
    expect(settings(domain).auth).toBe("domain");
    expect(()=>settings({...domain,smtp:"other.test"})).toThrow();
    expect(()=>settings({...domain,email:"mark@fast.alt"})).toThrow();
    expect(()=>settings({...domain,auth:"microsoft"})).toThrow();
    const ms={...first,auth:"microsoft" as const,imap:"outlook.office365.com",
      smtp:"smtp-mail.outlook.com",clientId:crypto.randomUUID()};
    expect(settings(ms).auth).toBe("microsoft");
    expect(()=>settings({...ms,imap:"imap.mail.test"})).toThrow();
  });
});
