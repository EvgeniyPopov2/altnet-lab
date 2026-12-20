export function messageError(e:unknown){
  return e instanceof Error&&/[а-яё]/i.test(e.message)?e.message:"Не удалось завершить операцию. Проверьте соединение и место в архиве.";
}
export const short=(id:string)=>id.slice(0,8)+"…"+id.slice(-6);
export const size=(n:number)=>n<1024?n+" Б":n<1048576?Math.ceil(n/1024)+" КиБ":(n/1048576).toFixed(1)+" МиБ";
export const stamp=(time:number)=>new Date(time).toLocaleString("ru-RU",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
