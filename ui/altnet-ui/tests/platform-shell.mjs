import assert from "node:assert/strict";
import {testPages} from "./qa-test-pages.mjs";
import {adapt} from "./qa-stage.mjs";
import {desktop,rig,last} from "./qa-workbench.mjs";

await testPages(async({p,url,btn,click,seed,block,width})=>{
  await desktop(p,["components/ProfileSiteImport"]);
  await adapt(p,"core/security/panelPolicy",`if(location.pathname.startsWith("/tests/"))nativePanel=()=>true;
    if(sessionStorage.getItem("test-locked")){status="error";sessionStorage.removeItem("test-locked");}`);
  await adapt(p,"core/sites/importSiteCar",`importSiteCar=async({source},cid,profile,signal)=>{
    window.trace.push([source,profile]);
    if(source==="contacts"&&!window.retry)return new Promise(resolve=>signal.addEventListener("abort",()=>resolve({})));
    if(source==="onion")throw Error("Нет связи");
    return {};
  };`);
  await rig(p,url,"platform-shell");
  await click("Найти сообщество");assert.equal(await last(p),"explore");
  for(const label of ["Настройки профиля","Добавить контакт"]){
    await p.evaluate(()=>window.trace.length=0);
    await click(label);assert.equal(await last(p),"settings");
  }
  await click("Получить через Yggdrasil и открыть");
  assert.deepEqual(await p.evaluate(()=>window.trace.slice(-2)),[["mesh","fast"],"ready"]);
  await click("Анонимный");
  await click("Отмена");
  assert.deepEqual(await last(p),["contacts","anon"]);
  await p.evaluate(()=>{window.phase="listening";window.retry=true;});
  await click("Проверить приём");await p.getByText("Приём через Tor включён.").waitFor();
  await click("Повторить поиск у контактов через Tor");assert.equal(await last(p),"ready");
  await p.getByText("Получить через Tor",{exact:true}).click();
  await p.getByLabel("Адрес onion-шлюза").fill("offline.invalid");
  await click("Получить через Tor и открыть");await p.getByText("Нет связи",{exact:true}).waitFor();
  await click("Паника отключена");assert.equal(await btn("Проверить приём").count(),0);
  await click("Проверить режим паники");await btn("Проверить приём").waitFor();
  await p.getByText(/С моих устройств/).click();
  assert(await btn("Загружается…").isDisabled());
  await click("Избранное");assert.equal(await btn("Загружается…").count(),0);
  await click("Проверить и открыть",p.locator("details").filter({hasText:"С моих устройств"}));
  await click("Закрыть");
  await click("Проверить и открыть",p.locator("details").filter({hasText:"С моих устройств"}));
  await click("Прикрепить");assert.deepEqual(await last(p),["light.png","sticker"]);
  await p.evaluate(()=>sessionStorage.setItem("test-locked","1"));
  await p.goto(url+"admin#section/messages");
  await click("Повторить проверку");
  await p.locator("main[role=alert]").waitFor({state:"detached"});
  if(width>400){
    await p.getByRole("button",{name:"Открыть профиль",exact:true}).first().click();
    await p.locator("[data-identity-state=absent]").waitFor();
  }
  await seed({blocks:[]});
  await click("Библиотека готовых сайтов");
  await p.getByRole("dialog",{name:"Галерея готовых сайтов"}).waitFor();
  await seed({blocks:[
    {id:"layout",type:"grid",cols:2,items:[],layoutPreset:[1,1],layoutCells:[[],[]]},
    {id:"moving",type:"p",text:"Маяк"}
  ]});
  const handle=p.locator('[data-canvas-block="moving"] [title="Перетащить блок в ячейку"]');
  const cell=block("layout").locator("[data-layout-cell]").last();
  await handle.click();await handle.dragTo(cell);
  await cell.locator('[data-layout-block="moving"]').waitFor();
});
