import {describe,expect,it} from "vitest";
import {createAccount,invitation,lockAccount,sealAccountData,signReputationStatement,signReputationV2} from "./account";
import {digest} from "./accountCrypto";
import {readBook} from "./accountService";
import {prepareAnonymousReputationMerge} from "./anonymousReputationMerge.experimental";
import {reputationGraphBundle} from "./reputationGraph";
import {evaluateReputationV2} from "./reputationV2";

describe("Проверка исторического входящего журнала (только QA)",()=>{
  it("фиксирует локальную запись до асинхронного чтения",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),author=await createAccount(options);
    try {
      const card=invitation(author.session,"anon");
      const token=await signReputationStatement(author.session,"anon",{kind:"person",id:"a".repeat(64),mark:"caution",label:""});
      const row={revision:1,vault:recipient.vault,book:await sealAccountData(recipient.session,
        JSON.stringify({anon:[{token:card,removed:false}],fast:[]}))};
      const originalVault=row.vault,message={id:await digest(token),sender:author.session.personas.anon.id,device:author.session.deviceIds.anon,token};
      const preparing=prepareAnonymousReputationMerge(recipient.session,row,message,new AbortController().signal);
      row.revision=50;row.vault="synthetic-other-vault";
      const prepared=await preparing;
      expect(prepared.next!.revision).toBe(2);expect(prepared.next!.vault).toBe(originalVault);
    } finally {lockAccount(recipient.session);lockAccount(author.session);}
  },60000);
  it("фиксирует сетевое сообщение до чтения адресной книги",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),author=await createAccount(options);
    try {
      const card=invitation(author.session,"anon"),subject={kind:"person" as const,id:"a".repeat(64),label:""};
      const first=await signReputationStatement(author.session,"anon",{...subject,mark:"caution"});
      const second=await signReputationStatement(author.session,"anon",{...subject,mark:"trusted"});
      const row={revision:1,vault:recipient.vault,book:await sealAccountData(recipient.session,
        JSON.stringify({anon:[{token:card,removed:false}],fast:[]}))};
      const message={id:await digest(first),sender:author.session.personas.anon.id,device:author.session.deviceIds.anon,token:first};
      const nextId=await digest(second);
      const preparing=prepareAnonymousReputationMerge(recipient.session,row,message,new AbortController().signal);
      message.id=nextId;message.token=second;
      const prepared=await preparing;
      const stored=await readBook(recipient.session,prepared.next!);
      expect(stored.book.receivedReputation!.anon.map(x=>x.token)).toEqual([first]);
    } finally {lockAccount(recipient.session);lockAccount(author.session);}
  },60000);
  it("повтор старого графа не стирает отзыв и не меняет чужую историю",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),author=await createAccount(options);
    try {
      const card=invitation(author.session,"anon"),subject={kind:"person" as const,id:"a".repeat(64)};
      const first=await signReputationV2(author.session,"anon",subject,"caution",[]);
      const withdrawal=await signReputationV2(author.session,"anon",subject,null,[await digest(first)]);
      const book=await sealAccountData(recipient.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[],
        reputation:{anon:[{kind:"person",id:"b".repeat(64),mark:"trusted",label:"Моя заметка"}],fast:[]}}));
      const row={revision:1,vault:recipient.vault,book},sender=author.session.personas.anon.id;
      const wrap=async(tokens:string[])=>{const token=reputationGraphBundle(tokens);return {id:await digest(token),sender,device:author.session.deviceIds.anon,token};};
      const signal=new AbortController().signal;
      const newest=await prepareAnonymousReputationMerge(recipient.session,row,await wrap([first,withdrawal]),signal);
      expect(newest.next).not.toBeNull();
      const replay=await prepareAnonymousReputationMerge(recipient.session,newest.next!,await wrap([first]),signal);
      expect(replay.next).toBeNull();
      const stored=await readBook(recipient.session,newest.next!);
      expect(stored.book.reputation?.anon[0].label).toBe("Моя заметка");
      const result=await evaluateReputationV2("anon",card,subject,stored.book.receivedReputation!.anon.map(x=>x.token));
      expect(result.state).toBe("revoked");expect(result.mark).toBeNull();
    } finally {lockAccount(recipient.session);lockAccount(author.session);}
  },60000);
  it("не подтверждает оценку, если её id уже принадлежит записи с другим отправителем",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),author=await createAccount(options);
    try {
      const card=invitation(author.session,"anon");
      const token=await signReputationStatement(author.session,"anon",{kind:"person",id:"a".repeat(64),mark:"caution",label:""});
      const id=await digest(token),sender=author.session.personas.anon.id;
      const wrongSender=sender==="c".repeat(64)?"d".repeat(64):"c".repeat(64);
      const book=await sealAccountData(recipient.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[],
        receivedReputation:{anon:[{id,sender:wrongSender,token}],fast:[]}}));
      const row={revision:1,vault:recipient.vault,book};
      const message={id,sender,device:author.session.deviceIds.anon,token};
      await expect(prepareAnonymousReputationMerge(recipient.session,row,message,new AbortController().signal)).rejects.toThrow();
    } finally {lockAccount(recipient.session);lockAccount(author.session);}
  },60000);
});
