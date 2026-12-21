import process from "node:process";
import { defineConfig } from "vite";
import { adminProxy } from "./edge-proxy";

const proxy = {
  "/admin/v1/": adminProxy(process.env.NEXUS_EDGE_HANDOFF),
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
