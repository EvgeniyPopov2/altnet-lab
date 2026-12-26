import {base64url} from "multiformats/bases/base64";
import {requireValue} from "../identity/accountCrypto";

// Никаких внешних ссылок, контейнеров, профилей цвета или размеров из сети.
// Обложка и кадр превью используют один блок 8×8 с прореживанием цвета 4:2:0.
const poster={w:256,h:144,limit:3400,prefix:"b3."};
const still={w:80,h:48,limit:500,prefix:"p3."};
export function frameSize(small=false){
  const {w,h}=small?still:poster;
  return [w,h] as const;
}
const basis=Float64Array.from({length:64},(_,i)=>{
  const k=i>>3;
  return (k ? .5 : Math.SQRT1_2/2)*Math.cos((2*(i%8)+1)*k*Math.PI/16);
});
const order=Array.from({length:64},(_,i)=>i);
const freq=(i:number)=>(i>>3)**2+(i%8)**2;
order.sort((a,b)=>freq(a)-freq(b));
const weight=order.map(i=>1+freq(i)/18);
const byte=(n:number)=>Math.max(0,Math.min(255,Math.round(n)));
function planes(small:boolean){
  const {w,h}=small?still:poster;
  return [new Uint8Array(w*h),new Uint8Array(w*h/4),new Uint8Array(w*h/4)];
}

// Два одномерных прохода дискретного косинусного преобразования.
function transform(input:Float64Array,temp:Float64Array,out:Float64Array,inverse:boolean){
  for(let pass=0;pass<2;pass++){
    const a=pass?temp:input,b=pass?out:temp;
    for(let i=0;i<8;i++)for(let j=0;j<8;j++){
      let sum=0;
      for(let x=0;x<8;x++)sum+=a[i*8+x]*basis[inverse?x*8+j:j*8+x];
      b[j*8+i]=sum;
    }
  }
}
function compress(blocks:Float64Array,step:number,limit:number){
  const stream=new Uint8Array(limit);
  let p=0;
  stream[p++]=step;
  for(let i=0;i<blocks.length;i+=64){
    stream[p++]=byte(blocks[i]/8);
    let skip=0;
    for(let k=1;k<64;k++){
      const n=Math.max(-127,Math.min(127,Math.round(blocks[i+order[k]]/(step*weight[k]))));
      if(!n){skip++;continue;}
      while(skip>=16){stream[p++]=240;skip-=16;}
      if(Math.abs(n)<=7)stream[p++]=(skip<<4)|(n&15);
      else{stream[p++]=(skip<<4)|8;stream[p++]=n&255;}
      skip=0;
    }
    stream[p++]=0;
    if(p>limit)return;
  }
  return stream.subarray(0,p);
}

export function encodeCinema(data:Uint8ClampedArray,small=false){
  const {w,h,prefix,limit}=small?still:poster;
  requireValue(data.length===w*h*4);
  const channels=planes(small);
  for(let y=0;y<h;y+=2)for(let x=0;x<w;x+=2){
    let u=0,v=0;
    const c=(y*w/4)+(x>>1);
    for(const i of [y*w+x,y*w+x+1,(y+1)*w+x,(y+1)*w+x+1]){
      const r=data[4*i],g=data[4*i+1],b=data[4*i+2],l=.299*r+.587*g+.114*b;
      channels[0][i]=byte(l);u+=b-l;v+=r-l;
    }
    channels[1][c]=byte(128+u/(4*1.772));channels[2][c]=byte(128+v/(4*1.402));
  }
  const blocks=new Float64Array(w*h*1.5);
  const raw=new Float64Array(64),temp=new Float64Array(64);
  let p=0;
  channels.forEach((plane,k)=>{
    const width=k?w/2:w;
    for(let first=0;first<plane.length;first+=width*8)for(let x=0;x<width;x+=8){
      for(let i=0;i<64;i++)raw[i]=plane[first+x+(i>>3)*width+(i&7)];
      transform(raw,temp,blocks.subarray(p,p+64),false);
      p+=64;
    }
  });
  for(const step of [3,5,7,10,14,20,28,40,56,80,112,160,224,255]){
    const bytes=compress(blocks,step,limit);
    if(bytes)return prefix+base64url.encode(bytes);
  }
  // Для очень зашумлённой записи оставляем средние цвета блоков.
  for(let i=0;i<blocks.length;i++)if(i%64)blocks[i]=0;
  return prefix+base64url.encode(compress(blocks,255,limit)!);
}

// В плавном градиенте маленькие коэффициенты округляются до нуля. Сглаживаем
// только слабые перепады на стыках блоков, не размывая контрастный контур.
function smoothSeams(a:Uint8Array,w:number,h:number){
  function soften(i:number,step:number){
    const jump=a[i]-a[i-step],mag=Math.abs(jump);
    if(mag<2||mag>24||Math.abs(a[i-2*step]-a[i-step])+Math.abs(a[i+step]-a[i])>10)return;
    const change=jump*.42;
    for(let k=0;k<4;k++){
      const delta=Math.round(change*(1-k/4));
      a[i+k*step]=byte(a[i+k*step]-delta);
      a[i-(k+1)*step]=byte(a[i-(k+1)*step]+delta);
    }
  }
  for(let y=0;y<h;y++)for(let x=8;x<w;x+=8)soften(y*w+x,1);
  for(let y=8;y<h;y+=8)for(let x=0;x<w;x++)soften(y*w+x,w);
}

// За один проход проверяем все границы, включая хвост последнего блока.
// Обратное преобразование выполняется только для отображаемых карточек.
function unpack(bytes:Uint8Array,small:boolean,output?:Uint8ClampedArray){
  const {w,h,limit}=small?still:poster;
  const step=bytes[0];
  requireValue(step>=3&&bytes.length<=limit&&(!output||output.length===4*w*h));
  const channels=output?planes(small):undefined;
  const block=new Float64Array(64),temp=new Float64Array(64),out=new Float64Array(64);
  let p=1;
  for(let ch=0;ch<3;ch++){
    const width=ch?w/2:w,height=ch?h/2:h;
    for(let y=0;y<height;y+=8)for(let x=0;x<width;x+=8){
      requireValue(p+1<bytes.length);
      block.fill(0);block[0]=8*bytes[p++];
      let k=1;
      while(true){
        requireValue(p<bytes.length);
        const code=bytes[p++];
        if(!code)break;
        if(code===240){
          k+=16;
          requireValue(k<64&&p<bytes.length&&bytes[p]!==0);
          continue;
        }
        k+=code>>4;
        const low=code&15;
        requireValue(low!==0&&k<64);
        let value=low<8?low:low-16;
        if(low===8){
          requireValue(p<bytes.length);
          value=(bytes[p++]<<24)>>24;
          requireValue(Math.abs(value)>7&&value!==-128);
        }
        requireValue(Math.abs(value)*step*weight[k]<=1024+step*weight[k]/2);
        block[order[k]]=value*step*weight[k];k++;
      }
      if(channels){
        transform(block,temp,out,true);
        for(let i=0;i<64;i++)channels[ch][(y+(i>>3))*width+x+(i&7)]=byte(out[i]);
      }
    }
  }
  requireValue(p===bytes.length);
  if(!channels||!output)return;
  channels.forEach((plane,k)=>smoothSeams(plane,k?w/2:w,k?h/2:h));
  for(let i=0;i<w*h;i++){
    const x=i%w,y=Math.floor(i/w),c=(y>>1)*(w/2)+(x>>1);
    const dx=x===0||x===w-1?0:x%2?1:-1;
    const dy=y===0||y===h-1?0:y%2?w/2:-w/2;
    const chroma=(a:Uint8Array)=>(9*a[c]+3*a[c+dx]+3*a[c+dy]+a[c+dx+dy])/16-128;
    const l=channels[0][i],u=chroma(channels[1]),v=chroma(channels[2]);
    output[4*i]=l+1.402*v;output[4*i+1]=l-.344136*u-.714136*v;
    output[4*i+2]=l+1.772*u;output[4*i+3]=255;
  }
}
export function readCinema(encoded:string,small=false,output?:Uint8ClampedArray){
  const {prefix,limit}=small?still:poster;
  requireValue(encoded.startsWith(prefix)&&encoded.length<=4+Math.ceil(limit*4/3));
  const bytes=base64url.decode(encoded.slice(3));
  requireValue(prefix+base64url.encode(bytes)===encoded);
  unpack(bytes,small,output);
  return bytes;
}
