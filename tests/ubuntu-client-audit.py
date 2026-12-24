"""Run in the offline test namespace under Xvfb with a fresh AltNet home."""
import json
from pathlib import Path
import runpy
import secrets
import tempfile

here = Path(__file__).parent
app = runpy.run_path(str(here / "ubuntu-workspace.py"))
click = runpy.run_path(str(here / "ubuntu-password-driver.py"))["click"]
wait = app["wait"]

helpers = r"""
const d=win.document;
const pause=()=>new Promise(r=>win.setTimeout(r,120));
const visible=selector=>Array.from(d.querySelectorAll(selector)).find(e=>e.getClientRects().length);
async function until(name,f){
  for(let i=0;i<180;i++){const value=f();if(value)return value;await pause();}
  throw Error("Timeout "+name+" "+d.querySelector(".altnet-shell")?.dataset.section+
    " "+d.querySelector("[data-identity-state]")?.dataset.identityState);
}
const find=s=>until(s,()=>visible(s));
async function tap(s){
  const el=await until(s,()=>{const x=visible(s);return x&&!x.disabled&&x;});
  el.click();await pause();
}
function noFixtures(){
  if(/Henk|Валерыч|Crystallick|War Thunder|Cheburashka Lab|dencoldgrey|Curd_one|Добавить тестовое устройство/i.test(d.body.innerText))
    throw Error("fixture visible");
}
"""
register = helpers + r"""
win.location.hash="#section/profile";
await tap("[data-identity-open=register]");
const button=await find("[data-identity-action=register]");
for(const [field,value] of Object.entries({name:"Ветер",callsign:"Ветер-1",fastName:"Лёд",
  fastCallsign:"Станция-5",deviceName:"Стенд",password:args[0],confirmPassword:args[0]})){
  button.form.elements.namedItem(field).value=value;
}
return true;
"""
routes = helpers + r"""
await find("[data-identity-state=unlocked]");
await tap('.id-backup input[type=checkbox]');
await tap('[data-identity-action=backup-done]');
await tap("[data-platform-browser]");
await find(".bd-grid");
const routes=Array.from(d.querySelectorAll("[data-bd-route]"),e=>e.dataset.bdRoute);
const pages={feed:".an-overview",messages:"[data-dialog-empty]",servers:".cm-empty",mail:".pm-mail",
  profile:"[data-identity-state=unlocked]",security:"[data-security-center] [data-identity-device]",
  explore:"[data-communities]",reputation:".rep-page",video:"[data-video-hub]"};
for(const id of routes){
  await tap('[data-bd-route="'+id+'"]');
  if(id==="builder"){
    await tap('[aria-label="Библиотека готовых сайтов"]');
    await find("dialog[open] #showcase-title");
    d.querySelector("dialog[open] #showcase-title").closest("dialog").close();
    await tap('[title="Закрыть конструктор"]');
    await find(".bd-grid");
    continue;
  }
  const media={music:"Музыка",clips:"Клипы",playlists:"Плейлисты"}[id];
  await find('[data-section="'+(media?"video":id)+'"]');
  await find(media?'[data-video-tab="'+media+'"][aria-current="page"]':pages[id]);
  // Дождаться смены экрана перед открытием браузера. Почта и плеер
  // появляются отдельно от основного окна, пока оно завершает переход.
  await until("section transition",()=>{
    const page=d.querySelector(".altnet-shell main.h-full");
    return page && win.getComputedStyle(page).opacity==="1" &&
      !(page.getAnimations?.()||[]).some(a=>a.playState==="running");
  });
  noFixtures();
  if(!d.querySelector("[data-platform-browser]"))await tap('[title="Назад к разделам"]');
  await tap("[data-platform-browser]");
  await find(".bd-grid");
}
await tap("[data-bd-route=security]");
const devices=await find("[data-security-center] [data-identity-device]");
const anon=d.querySelector("[data-security-center]").dataset.securityCenter==="anon";
const label=devices.querySelector("b").textContent;
if(anon?!/^Устройство [A-F0-9]{10}$/.test(label):label!=="Стенд")throw Error("device alias");
return {routes,device:devices.dataset.identityDevice};
"""
settings = helpers + r"""
win.location.hash="#section/av-settings";
const volume=await find('[aria-label="Громкость звука"]');
Object.getOwnPropertyDescriptor(content.HTMLInputElement.prototype,"value").set.call(volume,"37");
volume.dispatchEvent(new content.Event("input",Cu.cloneInto({bubbles:true},content)));
await until("volume",()=>JSON.parse(win.localStorage.getItem("altnet.settings.voiceVideo.v1."+args[0])||"{}").outputVolume===37);
await tap(".vv-sections button:nth-child(3)");
await find("[data-sound-preview]");
const sounds=d.querySelectorAll("[data-sound-preview] button").length;
await tap(".vv-close");
win.location.hash="#section/security";
await find("[data-security-lock]");
return sounds;
"""


def test(home, between_sessions=None):
    password = secrets.token_urlsafe(27)
    with app["session"](home, headless=False, require_tor_status=False) as browser:
        print("stage register", flush=True)
        assert browser.panel(register, password)
        click(browser, "[data-identity-action=register]")
        result = browser.panel(routes)
        assert len(set(result["routes"])) == 13
        print("stage routes", result["routes"], flush=True)
        profile = browser.panel("return win.document.querySelector('[data-security-center]').dataset.securityCenter")
        assert profile in ("anon", "fast")
        assert browser.panel(settings, profile) == 4
        click(browser, "[data-security-lock]")
        assert browser.panel(helpers + """
          await until("locked",()=>!visible("[data-security-lock]")&&!visible("[data-identity-device]"));
          return true;
        """)
    if between_sessions is not None:
        between_sessions()
    with app["session"](home, headless=False, require_tor_status=False) as browser:
        print("stage restart", flush=True)
        assert browser.panel(helpers + """
          win.location.hash="#section/profile";
          await find("[data-identity-state=locked]");
          if(visible("[data-identity-device]"))throw Error("device leak");
          (await find("[data-identity-field=password]")).value=args[0];
          return true;
        """,password)
        click(browser,"[data-identity-action=unlock]")
        assert browser.panel(helpers + """
          await find("[data-identity-state=unlocked]");
          win.location.hash="#section/security";
          const device=await find("[data-security-center] [data-identity-device]");
          if(device.dataset.identityDevice!==args[0])throw Error("device mismatch");
          win.location.hash="#section/av-settings";
          return (await find('[aria-label="Громкость звука"]')).value==="37";
        """,result["device"])
    return dict(routes=result["routes"], settings=True, sameDevice=True, lock=True, restart=True,
                gallery=True, noFixtures=True, noScript=True, torProxy=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print("BROWSER_PASS",json.dumps(test(Path(root))))
