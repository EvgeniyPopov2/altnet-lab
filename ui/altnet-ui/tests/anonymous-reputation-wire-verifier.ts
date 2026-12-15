/** Изолированный тестовый адаптер к настоящей проверке AltNet. Не IPC продукта. */
import {createInterface} from "node:readline";
import {digest} from "../src/core/identity/accountCrypto";
import {verifyAnonymousReputation} from "../src/core/identity/anonymousReputationReceiver.experimental";

const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
for await (const line of lines) {
  try {
    const request=JSON.parse(line);
    const {token,card,sender,device,recipient}=request;
    const checked=await verifyAnonymousReputation({id:await digest(token),sender,device,token},recipient,card,new AbortController().signal);
    process.stdout.write(JSON.stringify({ok:true,eventCount:checked.records.length})+"\n");
  } catch {
    process.stdout.write('{"ok":false}\n');
  }
}
