import {createRoot} from "react-dom/client";
import type {ComponentType} from "react";
import "../../src/index.css";

export function mount(Dialog: ComponentType<{panic:boolean;native:boolean}>){
  const node=document.createElement("main");
  document.body.appendChild(node);
  createRoot(node).render(<Dialog panic={false} native/>);
}
