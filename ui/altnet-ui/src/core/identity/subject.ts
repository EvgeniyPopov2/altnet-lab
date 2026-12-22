import {alphaOf,trimMask,type Pixels} from "./stickerMask";

// Конкурирующие области растут от рамки и от точки объекта. Цена пути определяется
// самым сильным перепадом цвета, а не длиной пути до пикселя.
export function subject(p:Pixels,point?:number){
  const {width:w,height:h,data}=p,n=w*h;
  const mask=alphaOf(p),border:number[]=[];
  if(w<5||h<5)throw Error("Слишком маленькое изображение.");
  const color=new Uint8Array(n*3);
  for(let i=0;i<n;i++){
    const x=i%w,y=Math.floor(i/w);
    if(!x||!y||x===w-1||y===h-1||!mask[i])border.push(i);
    for(let k=0;k<3;k++){
      const a=i*4+k;
      color[i*3+k]=(!x||!y||x===w-1||y===h-1)?data[a]:
        (data[a]*8+data[a-4]+data[a+4]+data[a-4*w]+data[a+4*w])/12;
    }
  }
  const diff=(a:number,b:number)=>Math.max(Math.abs(color[3*a]-color[3*b]),Math.abs(color[3*a+1]-color[3*b+1]),
    Math.abs(color[3*a+2]-color[3*b+2]),Math.abs(mask[a]-mask[b]));
  function flood(start:number[]){
    const cost=new Uint16Array(n).fill(256);
    const buckets:number[][]=Array.from({length:256},()=>[]);
    for(const i of start){cost[i]=0;buckets[0].push(i);}
    for(let level=0;level<256;level++){
      const list=buckets[level];
      while(list.length){
        const i=list.pop()!;
        if(cost[i]!==level)continue;
        if(i%w)visit(i,i-1);
        if(i%w<w-1)visit(i,i+1);
        if(i>=w)visit(i,i-w);
        if(i<n-w)visit(i,i+w);
      }
    }
    function visit(i:number,j:number){
      if(cost[j]<=cost[i])return;
      const next=Math.max(cost[i],diff(i,j));
      if(next<cost[j]){cost[j]=next;buckets[next].push(j);}
    }
    return cost;
  }
  const back=flood(border);
  // Сопоставляем целые замкнутые области. Иначе контрастная деталь
  // (например глаз) выигрывает у силуэта, внутри которого находится.
  if(point!==undefined&&(!Number.isInteger(point)||!mask[point]||back[point]<4))throw Error("Коснитесь центра объекта.");
  const queue=new Int32Array(n),labels=new Int32Array(n),out=new Uint8ClampedArray(n);
  let best=0,winner=0,label=0;
  let peak=0;
  for(const v of back)peak=Math.max(peak,v);
  const threshold=point!==undefined?Math.min(back[point],Math.max(4,Math.min(18,Math.round(back[point]*.35)))):Math.max(5,Math.min(18,Math.round(peak*.18)));
  for(let seed=0;seed<n;seed++){
    if(labels[seed]||back[seed]<threshold||!mask[seed])continue;
    let end=0,score=0;
    label++;
    const visit=(j:number)=>{
      if(labels[j]||back[j]<threshold||!mask[j])return;
      queue[end++]=j;labels[j]=label;
      const dx=j%w/w-.5,dy=Math.floor(j/w)/h-.5;
      score+=Math.min(back[j],55)/(1+12*(dx*dx+dy*dy));
    };
    visit(seed);
    for(let k=0;k<end;k++){
      const i=queue[k];
      if(i%w)visit(i-1);
      if(i%w<w-1)visit(i+1);
      if(i>=w)visit(i-w);
      if(i<n-w)visit(i+w);
    }
    if(score>best){best=score;winner=label;}
  }
  if(point!==undefined)winner=labels[point];
  if(!winner)throw Error("Не вижу границу. Укажите объект или используйте кисть.");
  // Умеренное сглаживание только на границе выбранной области.
  for(let i=w+1;i<n-w-1;i++)if(labels[i]===winner){
    const around=Number(labels[i-1]===winner)+Number(labels[i+1]===winner)+Number(labels[i-w]===winner)+Number(labels[i+w]===winner);
    out[i]=mask[i]*(around<4?.32+.16*around:1);
  }
  const box=trimMask(out,w);
  if(box.width*box.height<Math.min(n*.002,40))throw Error("Коснитесь более крупной области объекта.");
  return out;
}
