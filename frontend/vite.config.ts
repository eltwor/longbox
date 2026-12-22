/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Bind all interfaces so the app is reachable from other devices on the
    // LAN (http://<pc-ip>:5173); the API stays on 127.0.0.1 behind the proxy.
    // allowedHosts because vite 6+ blocks non-localhost Host headers.
    host: "0.0.0.0",
    strictPort: true,
    allowedHosts: true,
    proxy: {
      "/library": "http://127.0.0.1:8000",
      "/notifications": "http://127.0.0.1:8000",
      "/push": "http://127.0.0.1:8000",
      "/pending": "http://127.0.0.1:8000",
      "/issues": "http://127.0.0.1:8000",
      "/series": "http://127.0.0.1:8000",
      "/lists": "http://127.0.0.1:8000",
      "/discovery": "http://127.0.0.1:8000",
      "/editions": "http://127.0.0.1:8000",
      "/history": "http://127.0.0.1:8000",
      "/volumes": "http://127.0.0.1:8000",
      "/characters": "http://127.0.0.1:8000",
      "/search": "http://127.0.0.1:8000",
      "/creators": "http://127.0.0.1:8000",
      "/user-editions": "http://127.0.0.1:8000",
      "/covers": "http://127.0.0.1:8000",
      "/fetches": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
      "/reads": "http://127.0.0.1:8000",
      "/session": "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.tsx", "src/**/*.test.ts"],
  },
});
