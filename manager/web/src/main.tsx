import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { PendingOverlay } from "./components/ui";
import "./index.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
    <PendingOverlay />
  </StrictMode>,
);
