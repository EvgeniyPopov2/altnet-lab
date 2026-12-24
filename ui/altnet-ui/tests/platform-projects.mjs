import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {chromium,firefox} from "playwright";
import {readFile} from "node:fs/promises";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    for(const width of [1440,390]){
      const p=await browser.newPage({viewport:{width,height:900},reducedMotion:"reduce"});
      const errors=[];
      p.on("pageerror",e=>errors.push(e.message));
      p.setDefaultTimeout(4800);
      await p.addInitScript(()=>localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]'));
      await p.goto(url+"admin#section/builder");
      const panel=p.locator('section[aria-label="Проекты сайтов"]');
      const button=(name,root=panel)=>root.getByRole("button",{name,exact:true});
      const active=()=>panel.locator('button[aria-current="true"]').innerText();
      const names=()=>panel.locator("ul button").allTextContents();
      const project=async()=>{
        if(width<600)await button("Открыть панель виджетов",p).click();
        await button("Проект",p.locator(".builder-sidebar")).click();
        await panel.waitFor();
      };
      await project();
      const first=await active();
      const add=panel.getByLabel("Название нового проекта");
      await add.fill("  ");await button("Создать").click();
      await panel.getByText("Введите название проекта.").waitFor();
      assert.deepEqual(await names(),[first]);
      await add.fill("Север");await button("Создать").click();
      assert.equal(await active(),"Север");
      await panel.locator("summary").click();
      for(const [name,value] of [["Фон страницы","#182c43"],["Основной цвет текста","#ffffff"],["Акцент","#ffc600"]]){
        const color=panel.getByLabel(name,{exact:true});
        await color.fill(value);
        assert.equal(await color.inputValue(),value);
      }
      const show=panel.getByRole("checkbox");
      await show.uncheck();
      await add.fill("Север");await button("Дублировать").click();
      assert.equal(await active(),"Север (2)");
      assert.equal(await show.isChecked(),false);
      await show.check();
      const rename=panel.getByLabel("Переименовать текущий проект");
      await rename.fill(" сЕВЕР ");await button("Переименовать").click();
      await panel.getByText("Проект с таким названием уже существует.").waitFor();
      await rename.fill("Запад");await button("Переименовать").click();
      assert.equal(await active(),"Запад");
      await button("Север").click();
      assert.equal(await show.isChecked(),false);
      const [download]=await Promise.all([p.waitForEvent("download"),button("Скачать проект").click()]);
      const data=await readFile(await download.path());
      const saved=JSON.parse(data);
      assert.equal(saved.project.name,"Север");
      assert.equal(saved.project.document.theme.accent,"#ffc600");
      const upload=async buffer=>{
        const [picker]=await Promise.all([p.waitForEvent("filechooser"),button("Импорт проекта").click()]);
        await picker.setFiles({name:"qa.json",mimeType:"application/json",buffer});
      };
      const alerts=[];
      p.on("dialog",async d=>{
        alerts.push(d.message());
        if(d.type()==="confirm"&&alerts.filter(m=>m.includes("Удалить проект")).length===2)await d.accept();
        else await d.dismiss();
      });
      const invalid=p.waitForEvent("dialog");
      await upload(Buffer.from("{"));
      assert.match((await invalid).message(),/Не удалось импортировать проект/);
      assert.deepEqual(await names(),[first,"Север","Запад"]);
      await upload(data);
      await button("Север (2)").waitFor();
      assert.equal(await active(),"Север (2)");
      assert.equal(await show.isChecked(),false);
      await button("Удалить проект").click();
      assert.equal(await active(),"Север (2)");
      await button("Удалить проект").click();
      assert.deepEqual(await names(),[first,"Север","Запад"]);
      assert.equal(alerts.length,3);
      await button("Запад").click();
      assert.equal(await show.isChecked(),true);
      assert.deepEqual(errors,[]);
      console.log(engine.name(),width,"создание, копия, отмена, перенос, удаление");
      await p.close();
    }
  }finally{await browser.close();}
}
