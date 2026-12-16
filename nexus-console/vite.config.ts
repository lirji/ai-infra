declare const process: {env: Record<string,string|undefined>};
import { defineConfig } from "vite";
const proxy = {
  "/admin/v1/": "http://127.0.0.1:19100",
  "/v1/": process.env.NEXUS_LIVE==="1" ? "http://127.0.0.1:19120" : "http://127.0.0.1:19102",
};
export default defineConfig({
  build: {
    rollupOptions: {output: {
      onlyExplicitManualChunks: true,
      manualChunks(id) {
        if (/node_modules\/(axios|@tanstack)\//.test(id)) return "requests";
        if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return "react";
      },
    }},
  },
  server: {
    host: "127.0.0.1",
    port: 19104,
    strictPort: true,
    proxy,
    cors: false,
  },
  preview: {
    host: "127.0.0.1",
    port: 19104,
    strictPort: true,
    proxy,
    cors: false,
  },
});
