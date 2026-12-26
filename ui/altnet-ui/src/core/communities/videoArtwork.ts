import {base64url} from "multiformats/bases/base64";
import {requireValue} from "../identity/accountCrypto";

// Fixed stride, no embedded sizes, compressed files, URLs or metadata. Each 4×4
// tile has two RGB565 endpoints and sixteen 2-bit indices, always four colours.
export function artSize(wide:boolean){return wide?[200,40]:[128,72];}
type RGB=[number,number,number];
function rgb(word:number):RGB{
  return [Math.round((word>>11)*255/31),Math.round((word>>5&63)*255/63),Math.round((word&31)*255/31)];
}
function pack([r,g,b]:RGB){return Math.round(r*31/255)<<11|Math.round(g*63/255)<<5|Math.round(b*31/255);}
function mix(a:RGB,b:RGB):RGB{
  return [Math.round((2*a[0]+b[0])/3),Math.round((2*a[1]+b[1])/3),Math.round((2*a[2]+b[2])/3)];
}
function colours(low:number,high:number){
  const a=rgb(low),b=rgb(high);
  return [a,mix(a,b),mix(b,a),b];
}
function distance(a:RGB,b:RGB){
  return 3*(a[0]-b[0])**2+4*(a[1]-b[1])**2+2*(a[2]-b[2])**2;
}
export function encodeArt(data:Uint8ClampedArray,wide=false){
  const [width,height]=artSize(wide);
  requireValue(data.length===width*height*4);
  const bytes=new Uint8Array(width*height/2),view=new DataView(bytes.buffer);
  let at=0;
  for(let y=0;y<height;y+=4)for(let x=0;x<width;x+=4){
    let far=-1,low=0,high=0;
    const block:RGB[]=[];
    for(let i=0;i<16;i++){
      const n=((y+(i>>2))*width+x+(i&3))*4;
      const colour:RGB=[data[n],data[n+1],data[n+2]];
      for(const other of block){
        const error=distance(other,colour);
        if(error>far){far=error;low=pack(other);high=pack(colour);}
      }
      block.push(colour);
    }
    const palette=colours(low,high);
    let indices=0;
    for(let i=0;i<16;i++){
      let nearest=0;
      for(let j=1;j<4;j++)if(distance(block[i],palette[j])<distance(block[i],palette[nearest]))nearest=j;
      indices|=nearest<<(2*i);
    }
    view.setUint16(at,low);view.setUint16(at+2,high);view.setUint32(at+4,indices);at+=8;
  }
  return "b2."+base64url.encode(bytes);
}
export function drawArt(data:Uint8ClampedArray,bytes:Uint8Array,wide=false){
  const [width,height]=artSize(wide);
  requireValue(bytes.length===width*height/2&&data.length===width*height*4);
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  let at=0;
  for(let y=0;y<height;y+=4)for(let x=0;x<width;x+=4){
    const palette=colours(view.getUint16(at),view.getUint16(at+2));
    const indices=view.getUint32(at+4);at+=8;
    for(let i=0;i<16;i++){
      const n=((y+(i>>2))*width+x+(i&3))*4;
      data.set(palette[(indices>>>(2*i))&3],n);
      data[n+3]=255;
    }
  }
}
