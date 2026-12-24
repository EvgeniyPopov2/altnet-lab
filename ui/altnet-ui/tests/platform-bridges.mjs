import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(5800);
      p.setDefaultNavigationTimeout(16000);
      await p.addInitScript(()=>window===window.top&&localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      const btn=(name,root=p)=>root.getByRole("button",{name,exact:true});
      const click=(name,root)=>btn(name,root).click();
      // Exercise the real Ubuntu dialog with a local IPC double, never a live bridge.
      await p.route("**/*",route=>route.request().url().startsWith(url)&&route.request().method()==="GET"?route.continue():route.abort());
      await p.goto(url+"tests/fixtures/platform-dialog.html");
      await p.evaluate(async()=>{
        const {ManagedConnection}=await import("/src/components/BridgeConnection.tsx");
        const {mount}=await import("/tests/fixtures/platform-bridges.tsx");
        const state={managed:true,phase:"ready",connected:true,publicCount:2,manualCount:0,source:"cache"};
        window.ops=[];
        window.altNetRecords={batch:async(domain,[op])=>{
          if(domain!=="bridge-settings"||op.key!=="")throw Error("Некорректный запрос");
          const {op:action,value}=op;
          if(action!=="status")window.ops.push(action);
          switch(action){
            case "manual":
              if(value==="rejected")throw Error("Не принято");
              if(value!=="pending")throw Error("Неверные данные");
              await new Promise(resolve=>{window.release=resolve;});
              state.manualCount++;break;
            case "refresh":state.source="seed";break;
            case "switch":state.phase="paused";break;
            case "resume":state.phase="ready";break;
            case "disable":state.managed=false;break;
            case "enable":state.managed=true;break;
            case "import":
              if(!window.retry){window.retry=true;throw Error("Тест отмены");}
              state.source="imported";break;
            case "status":break;
            default:throw Error("Неожиданная операция");
          }
          return [{...state,importedFile:action==="import"}];
        }};
        mount(ManagedConnection);
      });
      const open=()=>click("Мосты Tor");
      await open();
      const dlg=p.getByRole("dialog"),lines=dlg.locator("#manual-bridges");
      const add=btn("Добавить и проверить",dlg);
      const refresh=btn("Обновить список",dlg);
      const act=name=>click(name,dlg);
      const note=pattern=>dlg.getByText(pattern).first().waitFor();
      await refresh.click();await note(/каталог из поставки/);
      await act("Сменить мост");await note(/приостановлено/);
      assert.ok(await refresh.isDisabled());
      await act("Возобновить");await note(/мост подтверждено/);
      await act("Использовать системный Tor");await note(/Выбран системный Tor/);
      assert.ok(await refresh.isDisabled());
      await act("Включить мосты AltNet");await note(/мост подтверждено/);
      await act("Импортировать каталог из файлов");await note(/Импорт не завершён/);
      await act("Импортировать каталог из файлов");await note(/Каталог сохранён/);
      assert.equal(await dlg.getByRole("alert").count(),0);
      assert.ok(await add.isDisabled());
      await lines.fill("rejected");await add.click();await note("Не принято");
      assert.equal(await lines.inputValue(),"rejected");
      await p.keyboard.press("Escape");await dlg.waitFor({state:"hidden"});await open();
      assert.equal(await lines.inputValue(),"");assert.equal(await dlg.getByRole("alert").count(),0);
      await lines.fill("pending");await add.click();await p.waitForFunction(()=>!!window.release);
      assert.ok(await add.isDisabled());
      await act("Закрыть");await open();await lines.fill("next-entry");
      await p.evaluate(()=>window.release());
      await note(/Личных 1/);
      assert.equal(await lines.inputValue(),"next-entry");
      await act("Закрыть");await open();
      assert.equal(await lines.inputValue(),"");
      assert.deepEqual(await p.evaluate(()=>window.ops),["refresh","switch","resume","disable","enable","import","import","manual","manual"]);
      assert.deepEqual(errors,[]);
      await p.close();console.log(engine.name(),width,"OK");
    }
  }finally{await browser.close();}
}
