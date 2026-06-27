import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// ATLAS dashboard (Session 8).
//   DEV  : `npm run dev` serves on :5173 with hot-reload; the useAtlasState hook
//          connects to the FastAPI backend on ws://127.0.0.1:8000/ws (CORS for
//          :5173 was configured in Session 7).
//   BUILD: `npm run build` → dist/, which FastAPI mounts at "/" so the whole
//          system runs from ONE process (python -m src.main). base "/" keeps the
//          built asset URLs (/assets/...) resolvable both same-origin and in dev.
export default defineConfig({
  plugins: [react()],
  base: "/",
  server: { port: 5173, strictPort: false },
  build: { outDir: "dist", emptyOutDir: true },
});
