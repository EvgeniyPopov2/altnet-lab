// Ephemeral Edge endpoint for the Ubuntu enrollment/revocation integration test.
import {readFile} from "node:fs/promises";
import {randomBytes} from "node:crypto";
import path from "node:path";
import {createInterface} from "node:readline";
import {chromium} from "playwright";

const dist=process.argv[2];
const browser=await chromium.launch({executablePath:process.env.DESIGN_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"});
const origin="http://127.0.0.1:49311";
const password=randomBytes(24).toString("base64url");
function answer(value) {process.stdout.write(JSON.stringify(value)+"\n");}
let stage="create-context";
try {
  const ctx=await browser.newContext({locale:"ru-RU"});
  await ctx.route("**/*", async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==origin) return route.abort();
    const name=url.pathname==="/admin" ? "index.html" : url.pathname.slice(1);
    if(!/^(index\.html|altnet-logo\.png|assets\/[\w.-]+|icons\/aura\/[\w.-]+|fonts\/manrope\/[\w.-]+)$/.test(name)) return route.abort();
    const mime={".html":"text/html;charset=utf-8",".js":"application/javascript",".css":"text/css",".png":"image/png",
      ".svg":"image/svg+xml",".woff2":"font/woff2",".ttf":"font/ttf"}[path.extname(name)];
    try { return await route.fulfill({body:await readFile(path.join(dist,name)),contentType:mime || "application/octet-stream"}); }
    catch { return route.abort(); }
  });
  await ctx.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",JSON.stringify(["intro/anon","intro/fast"])));
  const page=await ctx.newPage();
  page.setDefaultTimeout(18000);
  stage="open-isolated-account";
  await page.goto(origin+"/admin#section/profile");
  const root=page.locator("[data-identity-state]");
  await page.locator('[data-identity-state="absent"]').waitFor();
  await root.locator('[data-identity-open="enroll"]').click();
  stage="new-device-request";
  await root.locator('[name="deviceName"]').fill("Спутник Edge");
  await root.locator('[name="password"]').fill(password);
  await root.locator('[name="confirmPassword"]').fill(password);
  await root.locator('[data-identity-action="enroll-create"]').click();
  const field=name=>root.locator('[data-identity-value="'+name+'"]');
  await field("request").waitFor();
  await root.getByText("Показать секретный код",{exact:true}).click();
  const code=(await field("pairingCode").inputValue()).replace(/[\s:-]/g,"").toLowerCase();
  answer({request:await field("request").inputValue(),code});
  for await (const line of createInterface({input:process.stdin})) {
    const command=JSON.parse(line);
    if(command.op==="exit") break;
    if(command.op!=="finish") throw new Error();
    stage="import-approved-device";
    await root.getByRole("button",{name:"У меня есть ответ"}).click();
    await root.locator('[name="response"]').fill(command.response);
    await root.locator('[name="password"]').fill(password);
    await root.locator('[name="expectedFastFingerprint"]').fill(command.fingerprint);
    await root.locator('[data-identity-action="enroll-finish"]').click();
    await page.locator('[data-identity-state="unlocked"]').waitFor();
    await root.locator('[data-identity-mode="fast"]').click();
    const fingerprint=(await field("fingerprint").textContent()).replace(/[\s:-]/g,"").toLowerCase();
    const own=root.locator("[data-identity-device]").filter({hasText:"Это устройство"});
    const secondaryNotice=root.getByText("Устройствами и резервными копиями можно управлять с основного устройства.",{exact:true});
    answer({ok:fingerprint===command.fingerprint,deviceIsOwn:(await own.innerText()).includes("Спутник Edge"),
      secondary:await secondaryNotice.isVisible()});
  }
} catch {answer({error:stage});process.exitCode=1;} finally {await browser.close();}
