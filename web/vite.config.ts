import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import trackerControl from "./vite-plugin-tracker.mjs";

export default defineConfig({
  plugins: [react(), trackerControl()],
  server: {
    host: true,
    port: 5173,
  },
  build: {
    target: "es2020",
  },
});
