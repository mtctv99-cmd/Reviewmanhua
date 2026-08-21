import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import fs from "node:fs";
import path from "node:path";

function safeCopyPublicPlugin(): Plugin {
  return {
    name: "safe-copy-public",
    closeBundle() {
      const publicDir = path.resolve(__dirname, "public");
      const outDir = path.resolve(__dirname, "dist");
      if (!fs.existsSync(publicDir)) return;
      if (!fs.existsSync(outDir)) fs.mkdirSync(outDir, { recursive: true });

      const files = fs.readdirSync(publicDir);
      for (const file of files) {
        if (file.toLowerCase() === "desktop.ini" || file.startsWith(".")) continue;
        const src = path.join(publicDir, file);
        const dest = path.join(outDir, file);
        try {
          const stat = fs.statSync(src);
          if (stat.isFile()) {
            fs.copyFileSync(src, dest);
          }
        } catch {
          // ignore virtual file copy errors
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), safeCopyPublicPlugin()],
  publicDir: false,
  base: "./",
  server: {
    host: "127.0.0.1",
    port: 5173,
  },
  build: {
    outDir: "dist",
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: [],
  },
});
