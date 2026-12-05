/// <reference types="vitest/config" />
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The dashboard talks only to the API gateway. In development Vite proxies the
// gateway's routes (HTTP and the live WebSocket) so the browser sees one origin;
// in the container nginx does the same.
const gateway = process.env.DFTPS_GATEWAY_URL ?? "http://localhost:8000";
const proxy = {
  "/v1": { target: gateway, ws: true },
  "/health": { target: gateway },
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
  build: {
    target: "es2023",
    // Source maps for local builds; the container image is built without them.
    sourcemap: process.env.DFTPS_SOURCEMAP !== "false",
    chunkSizeWarningLimit: 900,
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
