import {Aperture,Compass,Headphones,Heart,Moon,Mountain,Orbit,Sun} from "lucide-react";
import {themes,type Cover} from "../../core/identity/storySeries";
import "./storyStudio.css";

const icons=[Orbit,Heart,Headphones,Mountain,Aperture,Compass,Sun,Moon];
const labels=["Орбита","Любимое","Музыка","Горы","Камера","Путешествия","Солнце","Луна"];
export function Badge({cover}:{cover?:Cover}){
  const Icon=icons[cover?.icon??0]??Orbit;
  return <span aria-hidden="true" className="pin-medal" data-palette={cover?.theme??0}><Icon size={28} strokeWidth={1.7}/></span>;
}
export function CoverPicker({value,change,label}:{value:Cover;change:(c:Cover)=>void;label:string}){
  return <section className="pin-design">
    <strong>{label}</strong>
    <div><Badge cover={value}/><input aria-label="Название обложки" placeholder="Название обложки" value={value.title}
      maxLength={30} onKeyDown={e=>{if(e.key==="Enter")e.preventDefault();}}
      onChange={e=>change({...value,title:e.target.value})}/></div>
    <div>{themes.map((name,theme)=><button type="button" key={name} aria-label={"Обложка · "+name} title={name}
      data-palette={theme} aria-pressed={value.theme===theme} onClick={()=>change({...value,theme})}/>)}</div>
    <div>{icons.map((Icon,icon)=><button type="button" key={icon} title={labels[icon]} aria-label={"Знак · "+labels[icon]}
      aria-pressed={icon===value.icon} onClick={()=>change({...value,icon})}><Icon size={17}/></button>)}</div>
  </section>;
}
