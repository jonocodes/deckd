import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ReflowHelp } from "./ReflowHelp";
import "./fonts";
import "./help.css";

/** A public page with no daemon: the size controls are a sandbox, so no ``onApply``/``onClose``. */
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <div className="help-page">
      <ReflowHelp />
    </div>
  </StrictMode>,
);
