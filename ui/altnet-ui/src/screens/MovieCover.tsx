import {useId} from "react";

// Без запроса к хранителям. Одинаковый CID узнаваем даже без сети.
const palettes=[
  ["#192544","#576598","#ffac84","#ffe1a3"],
  ["#102d35","#307e81","#87dcbe","#deffae"],
  ["#291942","#695190","#ea8caa","#ffc6aa"],
  ["#132440","#2465a2","#70cbe4","#f1fbff"],
  ["#322334","#a14950","#f49757","#fff2b0"],
];
export default function MovieCover({cid}:{cid:string}){
  const id=useId().replace(/:/g,"");
  const seed=Array.from(cid.slice(-16),ch=>ch.charCodeAt(0));
  const [ink,mid,sky,light]=palettes[seed[0]%palettes.length];
  const variant=seed[2]%3;
  const x=260+(seed[3]%13)*21;
  const y=114+(seed[4]%7)*9;
  return <svg className="vh-art" viewBox="0 0 640 360" aria-hidden="true" preserveAspectRatio="xMidYMid slice">
    <defs>
      <linearGradient id={id} x2=".18" y2="1">
        <stop stopColor={ink}/><stop offset=".46" stopColor={mid}/><stop offset=".9" stopColor={sky}/>
      </linearGradient>
    </defs>
    <rect width="640" height="360" fill={"url(#"+id+")"}/>
    <g fill={light}>{Array.from({length:43},(_,i)=><circle key={i} cx={(i*seed[i%16]*17)%638} cy={(i*93+seed[(i+7)%16])%197} r={i%8?.95:2}/>)}</g>
    <g fill="none" stroke={light} opacity=".42" transform={"translate("+x+" "+y+")"}>
      {[88,104,144,210,270].map(r=><circle key={r} r={r} strokeDasharray={r===144?"3 6":undefined}/>)}
    </g>
    <circle cx={x} cy={y} r={67} fill={light}/>
    {variant===0?<g>
      {Array.from({length:12},(_,i)=><path key={i} d={"M0 "+(y+6+i*7)+"h640"} stroke={mid} strokeWidth={1+i/3}/>)}
      <path d="M0 224L94 156 192 233 286 202 347 239 471 173 640 234V360H0" fill={mid}/>
      <path d="M0 155L94 255 216 268 300 311 441 247 490 256 640 144V360H0" fill={ink}/>
      <path d="M340 360L315 334 396 302 427 253 414 301 367 336 390 360" fill={sky}/>
    </g>:variant===1?<g>
      <path d="M0 270Q117 273 266 187T640 205V360H0" fill={mid}/>
      <path d="M0 187Q86 152 234 230T640 214V360H0" fill={ink}/>
      {Array.from({length:11},(_,i)=><path key={i} d={"M0 "+(195+i*16)+"C170 "+(68+i*24)+" 386 "+(424-i*12)+" 640 "+(128+i*21)} stroke={sky} opacity=".64" fill="none" strokeWidth="2"/>)}
    </g>:<g>
      <ellipse cx={x} cy={y} rx="153" ry="18" fill="none" stroke={sky} strokeWidth="10" transform={"rotate(-21 "+x+" "+y+")"}/>
      <path d="M0 224L214 187 362 250 640 143V360H0" fill={mid}/>
      <path d="M0 256L193 226 337 298 500 204 640 249V360H0" fill={ink}/>
      {Array.from({length:6},(_,i)=><path key={i} d={"M"+(410+i*43)+" 360l-55 -171 20 -24 55 195Z"} fill={i%2?mid:sky} opacity=".64"/>)}
    </g>}
    <path d="M74 82h36M92 64v36M510 80h14m-7-7v14" stroke={light} strokeWidth="2"/>
  </svg>;
}
