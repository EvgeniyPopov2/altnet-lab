"""Проверка панели AltNet с временным профилем, тестовым CAR и без внешней сети."""
import json, runpy, tempfile
from pathlib import Path

here = Path(__file__).parent
app = runpy.run_path(str(here / 'ubuntu-workspace.py'))
fixture = json.loads((here / 'fixture.json').read_text())
script = r"""
const d=win.document;
const pause=()=>new Promise(r=>win.setTimeout(r,150));
async function wait(name,probe) {
 for(let n=0;n<360;n++){const x=probe();if(x)return x;await pause();}
 throw Error(name+' / '+(d.querySelector('.bd-translation')?.innerText||d.querySelector('.bd-downloads')?.innerText||d.querySelector('.browser-notices')?.innerText||d.querySelector('main')?.innerText||'').slice(0,200));
}
async function tap(sel){(await wait(sel,()=>d.querySelector(sel))).click();}
const url='ipfs://'+args[0], saved='altnet.browser.bookmarks.v1.anon';
await wait("app",()=>d.querySelector('.altnet-shell'));
if(args[2]){
 const key='profile:anon:'+args[0];
 const bytes=Uint8Array.from(atob(args[1]),c=>c.charCodeAt(0));
 await win.altNetRecords.batch('altnet-ipfs-site-cache',Cu.cloneInto([{op:'put',key,value:bytes.buffer}],content));
}
await tap('[data-platform-browser]');
await wait("start",()=>d.querySelector('.bd-grid'));
const routes=d.querySelectorAll('[data-bd-route]').length;
if(!args[2]){
 await wait("bookmark",()=>JSON.parse(win.localStorage.getItem(saved)||'[]')[0]?.url===url);
 if(win.localStorage.getItem("altnet.browser.translate.v1.anon")!=="ru")throw Error("settings");
}
await tap('[aria-label="Загрузки браузера"]');
await tap('.bd-downloads .bd-item button');
const page=()=>d.querySelector('.browser-page-frame')?.getAttribute("srcdoc")||"";
if(args[2]){
 await wait('original',()=>page().includes("Welcome to our website"));
 await tap('[aria-label="Добавить страницу в закладки"]');
 await tap('.bd-language');
 await tap('.bd-translation input');
}
await wait('translate',()=>{
 if(d.querySelector('.bd-translation')?.innerText.includes("Показан оригинал"))throw Error("Модель недоступна");
 return page().includes("Добро пожаловать");
});
const isolated=!page().includes('window.badTest')&&!page().includes('invalid.example')&&page().includes("Hello world")&&
 d.querySelector('.browser-page-frame').getAttribute("sandbox")==="allow-scripts";
const tabs=d.querySelectorAll('.browser-tab').length;
await tap('.browser-new-tab');
await wait('new',()=>d.querySelectorAll('.browser-tab').length===tabs+1);
await tap('.browser-tab--active .browser-tab-close');
await wait("close",()=>d.querySelectorAll('.browser-tab').length===tabs);
return {tabs,isolated,routes,translated:true,ipfs:true,bookmarked:JSON.parse(win.localStorage.getItem(saved))[0].url===url};
"""
with tempfile.TemporaryDirectory() as home:
    report = []
    for initial in (True,False):
        with app['session'](Path(home),require_tor_status=False) as browser:
            row = browser.panel(script,fixture['cid'],fixture['base64'],initial)
            print('stage',initial,row,flush=True)
            assert row == dict(tabs=2,isolated=True,routes=13,translated=True,ipfs=True,bookmarked=True)
            report.append(row)
    print("BROWSER_PASS",json.dumps(report))
