import {createRoot} from "react-dom/client";
import DesktopAir from "../../src/components/rtc/DesktopAir";
import "../../src/index.css";

export function mount(){
  const target=document.createElement("main");
  document.body.appendChild(target);
  const root=createRoot(target);
  root.render(<DesktopAir close={()=>root.unmount()}/>);
}
