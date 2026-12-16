export const format=new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1});
export function fmt(bytes:number|null|undefined){
  if(bytes==null||!Number.isFinite(bytes))return "—";
  const exponent=bytes>=2**40?4:bytes>=2**30?3:bytes>=2**20?2:bytes>=1024?1:0;
  return format.format(bytes/1024**exponent)+" "+["Б","КиБ","МиБ","ГиБ","ТиБ"][exponent];
}
