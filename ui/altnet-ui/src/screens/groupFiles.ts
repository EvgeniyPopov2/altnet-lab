export function download(text:string,name:string){
  const url=URL.createObjectURL(new Blob([text],{type:"application/octet-stream"}));
  const link=document.createElement("a");link.href=url;link.download=name+".altgroup";link.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),2000);
}
export async function read(file:File){
  if(file.size>6300000)throw Error("Слишком большой комплект.");
  return file.text();
}
