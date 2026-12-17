// Только для нового контейнера WebM, созданного локальным мультиплексором.
// Его SeekHead указывает в конец файла. Переносим Cues перед первым кластером,
// чтобы первый кадр VP9 по Tor по-прежнему требовал только начальные блоки.
const CUES=0x1c53bb6b, CLUSTER=0x1f43b675;
function invalid():never{throw Error("Некорректный индекс видео.");}
function read(b:Uint8Array,start:number,n:number){
  if(n<1||n>6||start+n>b.length)invalid();
  let v=0;
  for(let i=0;i<n;i++)v=v*256+b[start+i];
  return v;
}
function write(b:Uint8Array,start:number,n:number,value:number){
  if(!Number.isSafeInteger(value)||value<0||value>=256**n||start+n>b.length)invalid();
  for(let i=n-1;i>=0;i--){b[start+i]=value%256;value=Math.floor(value/256);}
}
function field(b:Uint8Array,at:number){
  const n=Math.clz32(b[at])-23;
  if(n>4)invalid();
  const id=read(b,at,n),sizeAt=at+n,width=Math.clz32(b[sizeAt])-23;
  const content=sizeAt+width,size=read(b,sizeAt,width)-2**(width*7);
  return {id,sizeAt,width,content,size,end:content+size};
}
function* children(data:Uint8Array,parent:ReturnType<typeof field>){
  if(parent.end>data.length)invalid();
  for(let i=parent.content;i<parent.end;){
    const row=field(data,i);
    if(row.end>parent.end)invalid();
    yield row;
    i=row.end;
  }
}

// Фиксированная ширина новых смещений устраняет зависимость размера
// указателя от конечного размера самого индекса.
function movedCues(data:Uint8Array,first:number,end:number){
  const output=new Uint8Array(data.length*3+16),offsets:number[]=[];
  let pos=0;
  function encode(at:number,depth:number){
    const row=field(data,at);
    if(row.end>data.length||depth>3)invalid();
    if(row.id===0xf1){
      const offset=read(data,row.content,row.size);
      if(offset<first||offset>=end)invalid();
      output[pos++]=0xf1;output[pos++]=0x84;
      offsets.push(pos);
      write(output,pos,4,offset);pos+=4;
    }else if([CUES,0xbb,0xb7].includes(row.id)){
      output.set(data.subarray(at,row.sizeAt),pos);
      pos+=row.sizeAt-at;
      const sizeAt=pos;
      pos+=4;
      for(let i=row.content;i<row.end;)i=encode(i,depth+1);
      write(output,sizeAt,4,0x10000000+pos-sizeAt-4);
    }else{
      if(![0xb3,0xf7,0xf0].includes(row.id))invalid();
      output.set(data.subarray(at,row.end),pos);
      pos+=row.end-at;
    }
    return row.end;
  }
  if(encode(0,0)!==data.length||!offsets.length)invalid();
  for(const at of offsets)write(output,at,4,read(output,at,4)+pos);
  return output.slice(0,pos);
}

export async function frontIndex(file:File,limit:number){
  const head=new Uint8Array(await file.slice(0,65536).arrayBuffer());
  const segment=field(head,field(head,0).end);
  if(segment.id!==0x18538067||segment.end!==file.size)invalid();
  const seek=field(head,segment.content);
  if(seek.id!==0x114d9b74)invalid();
  let first=seek.end;
  while(first<head.length&&field(head,first).id!==CLUSTER)first=field(head,first).end;
  if(first>=head.length)return file;
  for(const entry of children(head,seek)){
    const [target,pointer]=children(head,entry);
    if(target.id!==0x53ab||pointer.id!==0x53ac)invalid();
    if(read(head,target.content,target.size)!==CUES)continue;
    const relative=read(head,pointer.content,pointer.size);
    const start=segment.content+relative;
    // Огромный индекс не должен вытеснить первые кадры из стартового запроса.
    if(start<=first||file.size-start>128*1024)return file;
    const tail=new Uint8Array(await file.slice(start).arrayBuffer());
    if(field(tail,0).id!==CUES)invalid();
    const cues=movedCues(tail,first-segment.content,relative);
    const size=start+cues.length-segment.content;
    if(cues.length>192*1024||size+segment.content>limit)return file;
    write(head,pointer.content,pointer.size,first-segment.content);
    write(head,segment.sizeAt,segment.width,2**(segment.width*7)+size);
    return new File([head.slice(0,first),cues,file.slice(first,start)],file.name,{type:file.type,lastModified:0});
  }
  return file;
}
