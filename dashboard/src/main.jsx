import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";

// Single React entry. StrictMode is on in dev (double-invokes effects) — the
// useAtlasState hook's cleanup is written to survive that (no zombie sockets).
createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>
);
