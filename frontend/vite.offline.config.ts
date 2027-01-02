// The viewer of exported dashboards (src/offline): one script and one style, which the api
// puts into each file it makes (backend/opsis/exports/page.py). `npm run build` makes both
// this and the app.
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { type Plugin, defineConfig } from "vite";

/** The script stands inside a page, where these would end it or start a comment. In the
 * code they are only found in text, which means the same when it is written like this. */
const safeInsidePage = (): Plugin => ({
  name: "opsis-safe-inside-page",
  generateBundle(_, bundle) {
    for (const file of Object.values(bundle)) {
      if (file.type === "chunk") file.code = file.code.replace(/<(\/script|!--)/gi, "\\x3c$1");
    }
  },
});

export default defineConfig({
  plugins: [react(), tailwindcss(), safeInsidePage()],
  publicDir: false,
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    outDir: "dist-offline",
    sourcemap: false,
    // As a library: one script with everything in it, which loads nothing later.
    lib: { entry: "src/offline/main.tsx", formats: ["iife"], name: "opsis", fileName: () => "viewer.js", cssFileName: "viewer" },
  },
});
