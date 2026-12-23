// Три локальные аранжировки. В пакет уходит только номер мелодии.
// Only the three bundled compositions are cached. No imported audio here.
const builtins=new Map<number,Blob>();
export function score(track:number){
  const cached=builtins.get(track);
  if(cached)return cached;
  const tempo=[0,90,78,112][track];
  if(!tempo)throw Error();
  const hz=24000,beat=60/tempo,length=Math.round(hz*beat*32);
  const buffer=new Float32Array(length);
  function note(at:number,pitch:number,beats:number,level:number,bell=false){
    const freq=440*2**((pitch-69)/12),len=Math.floor(beats*beat*hz),start=Math.round(at*beat*hz);
    for(let i=0;i<len;i++){
      const t=i/hz,a=t*freq*Math.PI*2;
      const sample=bell?Math.sin(a+.16*Math.sin(2.01*a))+.16*Math.sin(3*a):Math.sin(a)+.11*Math.sin(a*2);
      const envelope=Math.min(1,t/(bell?.009:.09))*(1-i/len)**(bell?3:1.5);
      buffer[(start+i)%length]+=sample*envelope*level;
    }
  }
  const roots=[[50,46,53,48],[45,48,41,43],[40,43,38,45]][track-1];
  const steps=[[0,2,1,3,2,1,2,3],[2,1,3,2,0,1,2,1],[0,2,3,1,2,0,1,2]][track-1];
  for(let bar=0;bar<8;bar++){
    const root=roots[bar%4],minor=track===3?bar%4!==1&&bar%4!==2:bar%4===0;
    const chord=[root+12,root+(minor?15:16),root+19,root+26],at=bar*4;
    note(at,root-12,4,.21);
    chord.slice(0,3).forEach((p,j)=>note(at+.03*j,p-12,5,.075));
    for(let j=0;j<8;j++){
      if(track===2&&j%2)continue;
      const key=chord[steps[(j+(bar>=4?2:0))%8]],when=at+j*.5;
      note(when,key,2.1,j%2?.09:.17,true);
      note(when+.75,key,1.3,.04,true);
      if(track===3&&j%2===0)note(when,35,.42,.18);
    }
  }
  const song=wave(Int16Array.from(buffer,v=>Math.round(Math.tanh(v)*31000)));
  builtins.set(track,song);
  return song;
}
export function wave(samples:Int16Array){
  const hz=24000,length=samples.length;
  const wav=new ArrayBuffer(44+length*2),view=new DataView(wav);
  const tag=(i:number,s:string)=>{for(const ch of s)view.setUint8(i++,ch.charCodeAt(0));};
  tag(0,"RIFF");view.setUint32(4,36+length*2,true);tag(8,"WAVEfmt ");view.setUint32(16,16,true);
  view.setUint16(20,1,true);view.setUint16(22,1,true);view.setUint32(24,hz,true);view.setUint32(28,2*hz,true);
  view.setUint16(32,2,true);view.setUint16(34,16,true);tag(36,"data");view.setUint32(40,length*2,true);
  samples.forEach((v,i)=>view.setInt16(44+2*i,v,true));
  return new Blob([wav],{type:"audio/wav"});
}
