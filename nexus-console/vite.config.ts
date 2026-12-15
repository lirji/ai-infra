import { defineConfig } from "vite";
const proxy = {
  "/admin/v1/": "http://127.0.0.1:19100",
  "/v1/": "http://127.0.0.1:19102",
};
export default defineConfig({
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
