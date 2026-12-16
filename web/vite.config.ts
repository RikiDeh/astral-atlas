import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import markerIcons from "./vite-plugin-icons.mjs";
import trackerControl from "./vite-plugin-tracker.mjs";

export default defineConfig({
  plugins: [react(), trackerControl(), markerIcons()],
  server: {
    host: true,
    port: 5173,
  },
  build: {
    target: "es2020",
  },
});
