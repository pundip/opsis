import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { brotliCompress, gzip } from "node:zlib";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// In dev mode the API runs in the api container; compose.dev.yml sets VITE_API_PROXY.
const apiTarget = process.env.VITE_API_PROXY ?? "http://localhost:8080";

/** Beside every script and style, the same compressed. The api gives those to browsers that
 * take them (backend/opsis/frontend.py), so nothing is compressed while someone waits. */
const compressedCopies = (): Plugin => ({
  name: "opsis-compressed-copies",
  apply: "build",
  async writeBundle({ dir }, bundle) {
    const files = Object.keys(bundle).filter((name) => /^assets\/.*\.(js|css|svg|json)$/.test(name));
    await Promise.all(
      files.map(async (name) => {
        const path = join(dir!, name);
        const content = await readFile(path);
        await writeFile(`${path}.br`, await promisify(brotliCompress)(content));
        await writeFile(`${path}.gz`, await promisify(gzip)(content));
      }),
    );
  },
});

export default defineConfig({
  // Relative asset URLs: the backend injects <base href> at request time (brief 3.1).
  base: "./",
  plugins: [react(), tailwindcss(), compressedCopies()],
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
      "/manifest.webmanifest": apiTarget,
    },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});
