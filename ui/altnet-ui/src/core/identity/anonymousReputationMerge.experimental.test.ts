import {describe,expect,it} from "vitest";
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,signReputationStatement,signReputationV2} from "./account";
import {digest} from "./accountCrypto";
import {readBook} from "./accountService";
import {prepareAnonymousReputationMerge} from "./anonymousReputationMerge.experimental";
import {reputationGraphBundle} from "./reputationGraph";
import {evaluateReputationV2} from "./reputationV2";

describe("Подготовка входящей оценки Tor внутри доверенного владельца (QA)",()=>{
  it("проверяет контакт, сохраняет остальные данные и не добавляет повторно старую оценку",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),sender=await createAccount(options);
    const card=invitation(sender.session,"anon");
    const contacts={anon:[{token:card,removed:false}],fast:[]};
    const token=await signReputationStatement(sender.session,"anon",{kind:"person",id:"a".repeat(64),mark:"caution",label:""});
    const message={id:await digest(token),sender:sender.session.personas.anon.id,device:sender.session.deviceIds.anon,token};
    const signal=new AbortController().signal;
    try {
      for(const split of [false,true]) {
        const book=await sealAccountData(recipient.session,JSON.stringify(contacts));
        const reputation=split?await sealReputationData(recipient.session,JSON.stringify({reputation:{anon:[],fast:[]}})):undefined;
        const row={revision:1,vault:recipient.vault,book,...(reputation?{reputation}:{})};
        const prepared=await prepareAnonymousReputationMerge(recipient.session,row,message,signal);
        expect(prepared.next).not.toBeNull();
        const next=prepared.next!;
        expect(next.vault).toBe(row.vault);
        if(split)expect(next.book).toBe(row.book);
        const saved=await readBook(recipient.session,next);
        expect(saved.book.anon).toEqual(contacts.anon);
        expect(saved.book.receivedReputation?.anon).toEqual([{id:message.id,sender:message.sender,token}]);
        expect((await prepareAnonymousReputationMerge(recipient.session,next,message,signal)).next).toBeNull();
        await expect(prepareAnonymousReputationMerge(recipient.session,row,{...message,device:"f".repeat(64)},signal)).rejects.toThrow();
        await expect(prepareAnonymousReputationMerge(recipient.session,row,message,AbortSignal.abort())).rejects.toThrow();
        const removedBook=await sealAccountData(recipient.session,JSON.stringify({anon:[{token:card,removed:true}],fast:[]}));
        await expect(prepareAnonymousReputationMerge(recipient.session,{...row,book:removedBook},message,signal)).rejects.toThrow();
      }
    } finally {lockAccount(recipient.session);lockAccount(sender.session);}
  },60000);
  it("сохраняет отзыв, если позднее повторно пришёл старый граф",async()=>{
    const options={password:"изолированный тестовый пароль 42",name:"Тест",callsign:"Линия",deviceName:"QA"};
    const recipient=await createAccount(options),sender=await createAccount(options);
    try {
      const card=invitation(sender.session,"anon"),subject={kind:"person" as const,id:"a".repeat(64)};
      const first=await signReputationV2(sender.session,"anon",subject,"trusted",[]);
      const withdrawn=await signReputationV2(sender.session,"anon",subject,null,[await digest(first)]);
      const make=async(events:string[])=>{const token=reputationGraphBundle(events);return {token,id:await digest(token),
        sender:sender.session.personas.anon.id,device:sender.session.deviceIds.anon};};
      const book=await sealAccountData(recipient.session,JSON.stringify({anon:[{token:card,removed:false}],fast:[]}));
      const row={revision:1,vault:recipient.vault,book},signal=new AbortController().signal;
      const saved=(await prepareAnonymousReputationMerge(recipient.session,row,await make([first,withdrawn]),signal)).next!;
      expect((await prepareAnonymousReputationMerge(recipient.session,saved,await make([first]),signal)).next).toBeNull();
      const loaded=await readBook(recipient.session,saved);
      const result=await evaluateReputationV2("anon",card,subject,loaded.book.receivedReputation!.anon.map(v=>v.token));
      expect(result.state).toBe("revoked");
    } finally {lockAccount(recipient.session);lockAccount(sender.session);}
  },60000);
});
