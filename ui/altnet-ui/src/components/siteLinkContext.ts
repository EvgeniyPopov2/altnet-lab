import {createContext} from "react";

// Только оболочка может принять переход. Текст письма или сообщения не инициирует загрузку.
export const SiteLinkContext=createContext<((url:string,trigger:HTMLButtonElement)=>void)|undefined>(undefined);
