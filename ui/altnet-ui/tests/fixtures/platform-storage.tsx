import {createRoot} from "react-dom/client";
import {AttachmentStorage} from "../../src/components/AttachmentStorage";
import "../../src/index.css";

export function show(profile:"fast"|"anon"){
  createRoot(document.body.appendChild(document.createElement("main"))).render(<AttachmentStorage profile={profile}/>);
}
