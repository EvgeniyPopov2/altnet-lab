// Маска хранит только альфа-канал. Исходные пиксели не изменяются.
export type Pixels={width:number;height:number;data:Uint8ClampedArray};
export function alphaOf(source:Pixels){
  const n=source.width*source.height;
  if(!Number.isInteger(n)||n<1||n>512*512||n*4!==source.data.length)throw Error();
  return Uint8ClampedArray.from({length:n},(_,i)=>source.data[4*i+3]);
}
export function cutBackground(source:Pixels,mask:Uint8ClampedArray,tolerance:number,seed?:number){
  const {width:w,height:h,data}=source,n=w*h;
  if(mask.length!==n||n>512*512||!(tolerance>=0&&tolerance<=180))throw Error();
  const auto=seed===undefined,edge:number[]=[];
  for(let x=0;x<w;x++)edge.push(x,n-w+x);
  for(let y=1;y<h-1;y++)edge.push(y*w,(y+1)*w-1);
  // Самый частый цвет рамки. Если рамка уже прозрачна, пользователь выбирает фон сам.
  if(seed===undefined){
    const freq=new Map<number,number>();let max=0;
    for(const i of edge){
      const k=i*4;
      if(data[k+3]<32)continue;
      const key=(data[k]>>4)*256+(data[k+1]>>4)*16+(data[k+2]>>4);
      const count=(freq.get(key)??0)+1;
      freq.set(key,count);
      if(count>max){seed=i;max=count;}
    }
    if(max<edge.length*.06)throw Error("Укажите цвет фона касанием.");
  }
  if(seed===undefined||!Number.isInteger(seed)||seed<0||seed>=n||!data[seed*4+3])throw Error("Коснитесь фона на изображении.");
  const k=seed*4,visited=new Uint8Array(n),queue=new Int32Array(n),result=mask.slice();
  let end=0;
  function visit(i:number){
    if(visited[i])return;
    visited[i]=1;
    const j=i*4;
    if(!data[j+3])return;
    const d=Math.hypot(data[j]-data[k],data[j+1]-data[k+1],data[j+2]-data[k+2]);
    if(d>tolerance+12)return;
    const alpha=Math.max(0,(d-tolerance)/12);
    result[i]=Math.min(result[i],Math.round(data[j+3]*alpha));
    if(alpha<1)queue[end++]=i;
  }
  if(auto)edge.forEach(visit);else visit(seed);
  for(let cursor=0;cursor<end;cursor++){
    const i=queue[cursor];
    if(i>=w)visit(i-w);
    if(i+w<n)visit(i+w);
    if(i%w)visit(i-1);
    if(i%w!==w-1)visit(i+1);
  }
  if(!end||!result.some(a=>a>24))throw Error("Уменьшите допуск или выберите фон вручную.");
  return result;
}
export function brush(source:Pixels,mask:Uint8ClampedArray,x:number,y:number,r:number,restore:boolean){
  const {width:w,height:h,data}=source;
  for(let j=Math.max(0,y-r);j<=Math.min(h-1,y+r);j++)
    for(let i=Math.max(0,x-r);i<=Math.min(w-1,x+r);i++){
      const index=j*w+i,d=Math.hypot(i-x,j-y);
      if(d>r)continue;
      const weight=Math.min(1,r-d);
      mask[index]=mask[index]*(1-weight)+(restore?data[index*4+3]:0)*weight;
    }
}
export function trimMask(mask:Uint8ClampedArray,w:number){
  let x=w,y=mask.length,x2=-1,y2=-1;
  for(let i=0;i<mask.length;i++)if(mask[i]>5){
    const a=i%w,b=Math.floor(i/w);
    x=Math.min(x,a);y=Math.min(y,b);x2=Math.max(x2,a);y2=Math.max(y2,b);
  }
  if(x2<0)throw Error("Стикер пуст. Верните часть изображения.");
  return {x,y,width:x2-x+1,height:y2-y+1};
}
