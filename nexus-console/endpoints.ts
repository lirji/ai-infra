// Docker 与原生工作区可以并存。SDK 和监控链接始终指向当前构建对应的入口。
const prefix = import.meta.env.VITE_NEXUS_DOCKER === "1" ? "192" : "191";
export const localEndpoint = (suffix: "05" | "06" | "15" | "20") =>
  "http://127.0.0.1:" + prefix + suffix;
