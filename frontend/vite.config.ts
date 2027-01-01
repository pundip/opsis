import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In dev mode the API runs in the api container; compose.dev.yml sets VITE_API_PROXY.
const apiTarget = process.env.VITE_API_PROXY ?? "http://localhost:8080";

export default defineConfig({
  // Relative asset URLs: the backend injects <base href> at request time (brief 3.1).
  base: "./",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      // Keep ajv (which needs `unsafe-eval`) out of the bundle. See the aliased file.
      "@rjsf/validator-ajv8": fileURLToPath(new URL("./src/lib/rjsfValidatorAlias.ts", import.meta.url)),
    },
  },
  build: { outDir: "dist", sourcemap: false },
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    // Polling keeps hot reload working when the repo is on the Windows filesystem.
    watch: process.env.VITE_USE_POLLING ? { usePolling: true, interval: 300 } : undefined,
    proxy: {
      "/api": apiTarget,
      "/mcp": apiTarget,
      "/healthz": apiTarget,
      "/visual-frames": apiTarget,
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
