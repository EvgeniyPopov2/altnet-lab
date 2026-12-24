// Empty test contexts only. Keys and passphrases never leave the page.
import {strict as assert} from "node:assert";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
export async function register(page,names=["Полярник"],profile="anon"){
  return page.evaluate(async({names,profile})=>{
    const {accountService:a}=await import("/src/core/identity/accountService.ts");
    const {createAccount,invitation}=await import("/src/core/identity/account.ts");
    const info=name=>({name,callsign:name,fastName:name,fastCallsign:name,
      deviceName:"Лаборатория",password:crypto.randomUUID()});
    if(a.getSnapshot().status!=="absent")throw Error("Expected an empty test context");
    await a.register(info("Север"));
    const ids=[];
    for(const name of names){
      const {session}=await createAccount(info(name));
      const id=session.personas[profile].id;
      await a.trustContact(profile,invitation(session,profile),id);
      ids.push(id);
    }
    return ids;
  },{names,profile});
}

export async function community(page,title="Студия полярников"){
  const cid=CID.createV1(0x71,await sha256.digest(new TextEncoder().encode("alt-qa-"+title))).toString();
  await page.evaluate(()=>{location.hash="#section/explore";});
  await page.locator("[data-community-create]").click();
  await page.locator("[data-community-cid]").fill("ipfs://"+cid);
  await page.locator("[data-community-name]").fill(title);
  await page.locator("[data-community-publish]").click();
  const room=page.locator('[data-community-room="'+cid+'"]');
  await room.waitFor();
  const tag=(await room.locator(".cm-copy p").first().innerText()).split("#").at(-1);
  assert.match(tag,/^c[a-f0-9]{15}$/);
  return {room,tag,cid};
}
