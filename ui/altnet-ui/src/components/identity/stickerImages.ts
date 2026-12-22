export const art=import.meta.glob<string>("./stickers/*.webp",{eager:true,import:"default",query:"?url"});
export const stickerUrl=(key:string)=>art["./stickers/"+key+".webp"];
