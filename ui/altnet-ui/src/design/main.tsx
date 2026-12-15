import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import DesignWorkspace from "./DesignWorkspace";
import CallSignProvider from "./CallSignProvider";
import "./motifs.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode><CallSignProvider><DesignWorkspace /></CallSignProvider></StrictMode>
);
