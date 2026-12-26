import {createContext,useContext} from "react";
import type {Profile,ProfileView} from "../core/identity/accountService";
import type {NetworkView} from "../core/communities/catalogue";
import type {Change,Shelf} from "../core/sites/movieShelf";

export type Session={open?:import("./Discovery").OpenSite;play?:(m:import("../core/communities/travel").Picked)=>void;mode:Profile;owner:ProfileView;view:NetworkView;data:Shelf;change:(action:Change)=>void};
export const Social=createContext<Session|null>(null);
export function useSocial(){return useContext(Social);}
