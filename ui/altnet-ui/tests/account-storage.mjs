import assert from "node:assert/strict";
import {parseArgs} from "node:util";
import {chromium,firefox,webkit} from "playwright";

const {values}=parseArgs({options:{url:{type:"string",default:"http://127.0.0.1:5174"},engine:{type:"string",default:"chromium"}}});
const browser=await {chromium,firefox,webkit}[values.engine].launch(
  values.engine==="chromium" && process.env.DESIGN_BROWSER ? {executablePath:process.env.DESIGN_BROWSER} : {});
try {
  const context=await browser.newContext();
  const page=await context.newPage();
  // A minimal same-origin document keeps the preexisting application and any local services out of the test.
  const url=new URL("/account-storage-harness",values.url).href;
  await page.route(url,route=>route.fulfill({contentType:"text/html",body:"<!doctype html><meta charset=utf-8><title>Хранилище</title>"}));
  await page.goto(url);
  const result=await page.evaluate(async()=>{
    const {accountStore,ACCOUNT_DATABASE}=await import("/src/core/identity/accountStore.ts");
    const {encryptStableBrowserSnapshot}=await import("/src/core/migration/browserSnapshot.ts");
    const {decryptTransfer,newTransferKey}=await import("/src/core/migration/encryptedTransfer.ts");
    const one=accountStore(), two=accountStore();
    const row={revision:1,vault:"head..iv.secret.tag",book:"head..iv.contacts.tag"};
    const before=await one.read();
    const competing=await Promise.allSettled([one.write(0,row),two.write(0,{...row,book:"head..iv.diff.tag"})]);
    const winner=await one.read();
    const key=newTransferKey();
    const snapshot=JSON.parse(new TextDecoder().decode(await decryptTransfer(await encryptStableBrowserSnapshot(key),key)));
    const controller=new AbortController();controller.abort();
    const aborted=await Promise.allSettled([one.write(1,{...row,revision:2},controller.signal)]);
    const after=await two.read();
    // A malformed existing row must be preserved verbatim.
    const db=await new Promise((resolve,reject)=>{
      const req=indexedDB.open(ACCOUNT_DATABASE,1);req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
    });
    try {
      await new Promise((resolve,reject)=>{
        const tx=db.transaction("vault","readwrite");
        tx.objectStore("vault").put(null,"current");
        tx.oncomplete=resolve;tx.onabort=()=>reject(tx.error);
      });
      const malformed=await Promise.allSettled([one.read(),two.write(0,row)]);
      return {before,winner,after,completed:competing.map(x=>x.status).sort(),aborted:aborted[0].status,
        malformed:malformed.map(x=>x.status),snapshot};
    } finally {db.close();}
  });
  assert.equal(result.before,null);
  assert.deepEqual(result.completed,["fulfilled","rejected"]);
  assert.deepEqual(result.winner,result.after);
  assert.equal(result.aborted,"rejected");
  assert.deepEqual(result.malformed,["rejected","rejected"]);
  assert.deepEqual(result.snapshot,{version:1,local:[],databases:[]});
  console.log(values.engine,"— атомарная запись, конфликт, отмена, защита прежних данных и исключение из экспорта");
} finally {await browser.close();}
