import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const browser = await chromium.launch(process.env.DESIGN_BROWSER ? {executablePath:process.env.DESIGN_BROWSER} : {});
const output = process.env.ALT_QA_OUT || "H:/CodexData/Temp/profile-password-qa";
await mkdir(output, {recursive:true});
const original = "test-original-passphrase";
const replacement = "test-replacement-passphrase";
const origin = process.env.ALTNET_TEST_ORIGIN || "http://127.0.0.1:5189";

try {
  for (const [label, viewport] of [["desktop",{width:1440,height:900}],["mobile",{width:390,height:844}]]) {
    const context = await browser.newContext({viewport,locale:"ru-RU",reducedMotion:"reduce"});
    await context.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror",error=>errors.push(error.message));
    const action = name => page.locator(`[data-identity-action="${name}"]:visible`).click();
    const field = name => page.locator(`[data-identity-field="${name}"]:visible`);
    const status = name => page.locator(`[data-identity-state="${name}"]`).waitFor();
    const mode = name => page.locator(`[data-identity-mode="${name}"]`).click();
    const fingerprint = () => page.locator('[data-identity-value="fingerprint"]:visible').getAttribute("title");
    const fill = async values => { for (const [name,value] of Object.entries(values)) await field(name).fill(value); };
    await page.goto(`${origin}/admin#section/profile`);
    await status("absent");
    await page.locator('[data-identity-open="restore"]:visible').click();
    await page.getByText("Свежие копии восстанавливают контакты и личные отметки на момент сохранения. В старых копиях их может не быть. Переписка хранится отдельно.",{exact:false}).waitFor();
    await page.getByRole("button",{name:"К вариантам входа",exact:true}).click();
    await page.locator('[data-identity-open="enroll"]:visible').click();
    await page.getByText("Передайте запрос, затем получите ответ с контактами и отметками.",{exact:false}).waitFor();
    await page.getByRole("button",{name:"К вариантам входа",exact:true}).click();
    await page.locator('[data-identity-open="register"]:visible').click();
    await fill({name:"Луна",callsign:"След",fastName:"Маяк",fastCallsign:"Эфир",deviceName:"Проверка",password:original,confirmPassword:original});
    await action("register");
    await status("unlocked");
    await page.getByText("Показать код восстановления",{exact:true}).click();
    await page.getByRole("checkbox",{name:"Я сохранил копию и код отдельно"}).check();
    await action("backup-done");
    await mode("anon"); const anon = await fingerprint();
    await mode("fast"); const fast = await fingerprint();
    for (const [profile,oldPassword,newPassword] of [["fast",original,replacement],["anon",replacement,original]]) {
      await mode(profile);
      await action("password-toggle");
      await fill({currentPassword:oldPassword,password:newPassword,confirmPassword:newPassword});
      await page.locator('[data-identity-action="password-change"]').scrollIntoViewIfNeeded();
      await page.screenshot({path:`${output}/${label}-${profile}.png`});
      await action("password-change");
      await page.getByText("Пароль изменён.",{exact:true}).waitFor();
      await action("lock"); await status("locked");
      await field("password").fill(oldPassword); await action("unlock");
      await page.locator(".id-error[role=alert]").waitFor();
      await field("password").fill(newPassword); await action("unlock"); await status("unlocked");
      await mode("anon"); assert.equal(await fingerprint(),anon);
      await mode("fast"); assert.equal(await fingerprint(),fast);
    }
    assert.deepEqual(errors,[]);
    await context.close();
    console.log(label + " OK");
  }
} finally {
  await browser.close();
}
