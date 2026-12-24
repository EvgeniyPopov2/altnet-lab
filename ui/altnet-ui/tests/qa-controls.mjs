// Только для тестовых сборок Vite и esbuild. Один идентификатор на исходный JSX.
import ts from "typescript";
import {relative,dirname,join} from "node:path";
import {readFile,readdir} from "node:fs/promises";
const root=process.cwd();
export const tagger={
  name:"alt-qa-control-ids",enforce:"pre",
  transform(text,id){
    const file=relative(root,id).replaceAll("\\","/");
    if(!/^src\/.*\.tsx$/.test(file))return;
    const source=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
    const insert=[];
    function walk(node){
      if((ts.isJsxSelfClosingElement(node)||ts.isJsxOpeningElement(node))&&
        /^(button|input|textarea|select|a|form|summary)$/.test(node.tagName.getText(source))){
        const pos=source.getLineAndCharacterOfPosition(node.getStart(source));
        insert.push([node.tagName.end,file+":"+(pos.line+1)+":"+(pos.character+1)]);
      }
      ts.forEachChild(node,walk);
    }
    walk(source);
    if(!insert.length)return;
    for(const [idx,key] of insert.reverse())text=text.slice(0,idx)+' data-alt-qa="'+key+'"'+text.slice(idx);
    return {code:text,map:null};
  }
};

export const controlPlugin={
  name:"alt-qa-esbuild",
  setup(builder){
    builder.onLoad({filter:/\.tsx$/},async args=>{
      if(!process.env.ALT_QA_OUT)return;
      const result=tagger.transform(await readFile(args.path,"utf8"),args.path);
      if(result)return {contents:result.code,loader:"tsx"};
    });
  }
};

// The player imports the chat components. Resolve their eager Vite image
// catalogue during isolated esbuild tests with the same set of assets.
export const mediaFixtureAssets={
  name:"alt-qa-sticker-assets",
  setup(builder){
    builder.onLoad({filter:/[\\/]identity[\\/]stickerImages\.ts$/},async({path})=>{
      const dir=join(dirname(path),"stickers");
      const art={};
      for(const file of await readdir(dir))if(file.endsWith(".webp")){
        art["./stickers/"+file]="data:image/webp;base64,"+(await readFile(join(dir,file))).toString("base64");
      }
      if(!Object.keys(art).length)throw Error("Missing sticker assets");
      const input=await readFile(path,"utf8");
      const contents=input.replace(/import\.meta\.glob<string>\([^;\n]+\)/,()=>JSON.stringify(art));
      if(input===contents)throw Error("Unrecognized sticker manifest");
      return {contents,loader:"ts"};
    });
  }
};
