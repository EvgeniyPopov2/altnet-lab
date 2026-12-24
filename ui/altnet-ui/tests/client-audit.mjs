// From ui/altnet-ui: node tests/client-audit.mjs [report.json]
import ts from "typescript";
import {existsSync, readFileSync, writeFileSync, readdirSync} from "node:fs";
import {resolve,dirname,relative} from "node:path";
import {strict as assert} from "node:assert";

const visited=new Set(),controls=[],findings=[],markers=[],screens=new Set();
function follow(file){
  if(visited.has(file))return;
  visited.add(file);
  const text=readFileSync(file,"utf8");
  const source=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
  const name=relative(process.cwd(),file).replaceAll("\\","/");
  if(name.startsWith("src/screens/"))screens.add(name);
  for(const [i,line] of text.split("\n").entries()){
    if(/(?:\b(?:mock\w*|todo|fixme|stub|demo)\b|заглуш|(?<![а-я])мок(?:и|а|ов)?(?=[^а-я]|$)|не реализован|имитац|демонстрационн|скоро появится|в разработке|прототип)/iu.test(line))
      markers.push({file:name,line:i+1,snippet:line.trim().slice(0,130)});
  }
  function dependency(spec){
    if(!spec?.startsWith("."))return;
    const base=resolve(dirname(file),spec.replace(/\.js$/,""));
    const target=[base,base+"/index"].flatMap(b=>[".tsx",".ts",".mjs",".js",".jsx"].map(x=>b+x))
      .concat(/\.[cm]?[jt]sx?$/.test(spec)?[resolve(dirname(file),spec)]:[]).find(p=>existsSync(p));
    if(target)follow(target);
  }
  function inspect(node){
    if(ts.isImportDeclaration(node)&&!node.importClause?.isTypeOnly||ts.isExportDeclaration(node)&&!node.isTypeOnly)
      dependency(node.moduleSpecifier?.text);
    if(ts.isCallExpression(node)&&node.expression.kind===ts.SyntaxKind.ImportKeyword)dependency(node.arguments[0]?.text);
    if(ts.isJsxSelfClosingElement(node)||ts.isJsxOpeningElement(node)){
      const tag=node.tagName.getText(source);
      const attrs=node.attributes.properties;
      const keys=attrs.map(a=>a.name?.getText(source));
      const pos=source.getLineAndCharacterOfPosition(node.getStart(source));
      const info={file:name,line:pos.line+1,column:pos.character+1,tag};
      const flag=reason=>findings.push({...info,reason});
      if(["button","input","textarea","select","a","summary","form"].includes(tag)){
        const attr=k=>attrs[keys.indexOf(k)]?.initializer;
        // Only literals from source. Never collect field values or page contents.
        const literal=key=>{const a=attr(key);return a&&ts.isStringLiteral(a)?a.text:"";};
        const directText=parent=>ts.isJsxElement(parent)
          ?parent.children.filter(ts.isJsxText).map(x=>x.text.trim()).filter(Boolean).join(" "):"";
        const parent=node.parent;
        const caption=ts.isJsxOpeningElement(node)?directText(parent):"";
        const label=ts.isJsxOpeningElement(node)?parent.parent:parent;
        const labelText=ts.isJsxElement(label)&&label.openingElement.tagName.getText(source)==="label"?directText(label):"";
        info.label=(literal("aria-label")||literal("title")||caption||labelText||literal("placeholder")||literal("name")||"")
          .replace(/\s+/g," ").trim().slice(0,90);
        controls.push(info);
        if(tag==="button"&&!keys.some(k=>!k||/^on(Click|Pointer|Mouse|Key|Touch)/.test(k))&&!keys.includes("form")){
          let form=node.parent;
          while(form&&!(ts.isJsxElement(form)&&form.openingElement.tagName.getText(source)==="form"))form=form.parent;
          if(!form||attr("type")?.text==="button")flag("button without handler");
        }
        if(tag==="a"&&!keys.some(k=>!k||k==="href"||k==="onClick"))flag("anchor without target");
        if(keys.includes("disabled")&&(!attr("disabled")||attr("disabled").getText(source)==="{true}"))flag("permanently disabled");
        if(["input","textarea","select"].includes(tag)&&keys.some(k=>k==="value"||k==="checked")&&
          !keys.some(k=>!k||["onChange","onInput","readOnly","disabled","defaultChecked"].includes(k))&&attr("type")?.text!=="hidden")
          flag("check controlled field");
      }
      for(const a of attrs){
        const fn=a.initializer?.expression;
        if(/^on[A-Z]/.test(a.name?.getText(source))&&fn&&ts.isArrowFunction(fn)&&
          (ts.isBlock(fn.body)?!fn.body.statements.length:/^(?:undefined|null|false|void 0)$/.test(fn.body.getText(source))))
          flag("empty "+a.name.getText(source));
      }
    }
    ts.forEachChild(node,inspect);
  }
  inspect(source);
}
follow(resolve("src/main.tsx"));
const files=[...visited].map(p=>relative(process.cwd(),p).replaceAll("\\","/")).sort();
// Optionally check the compiled application as well. This catches accidental
// imports through barrel exports or through a dynamic entry missed above.
let bundles=0;
if(process.env.ALTNET_AUDIT_DIST){
  const root=resolve(process.env.ALTNET_AUDIT_DIST,"assets");
  const forbidden=/altnet\.security\.center\.v1|Добавить тестовое устройство|Примеры серверов|Звуковая панель \(мок\)|Это локальная имитация почты|\bHenk\b|War Thunder|Библиотека \(скоро\)|Доставка — мок|Моки \(для разработки\)/i;
  for(const entry of readdirSync(root)){
    if(!entry.endsWith(".js"))continue;
    bundles++;
    const match=forbidden.exec(readFileSync(resolve(root,entry),"utf8"));
    if(match)throw Error("Demo in "+entry+": "+match[0]);
  }
  assert.ok(bundles>0,"no compiled scripts found");
}
const summary={bundles,modules:files.length,screens:screens.size,controls:controls.length,
  buttons:controls.filter(c=>c.tag==="button").length,findings:findings.length,markers:markers.length};
console.log(JSON.stringify(summary));
if(process.argv[2])writeFileSync(process.argv[2],JSON.stringify({summary,files,controls,findings,markers},null,2));
assert.ok(screens.size>10&&controls.length>100,"incomplete graph");
for(const legacy of ["screens/Messages.tsx","screens/Servers.tsx","core/security/center.ts","components/rtc/CallWindow.tsx"])
  assert.ok(!files.includes("src/"+legacy),"legacy example in client: "+legacy);
assert.deepEqual(findings,[]);
