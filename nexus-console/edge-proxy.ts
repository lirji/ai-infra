import { existsSync, lstatSync, readFileSync } from "node:fs";
import process from "node:process";
import type { ProxyOptions } from "vite";

// 只有本机启动器指定的目录可以启用交接。PID 缺失、进程退出或标记异常时不向临时端口发请求。
function warming(handoff: string | undefined) {
  if (!handoff || !existsSync(handoff+".active")) return false;
  try {
    for (const name of [handoff+".active", handoff+".pid"]) {
      const info = lstatSync(name);
      if (!info.isFile() || info.uid !== process.getuid?.() || info.size > 10 || info.nlink !== 1) return false;
    }
    const id = readFileSync(handoff+".active", "ascii");
    if (!/^[1-9][0-9]{0,9}$/.test(id) || Number(id) < 2 || id !== readFileSync(handoff+".pid", "ascii")) return false;
    process.kill(Number(id), 0);
    return true;
  } catch {
    return false;
  }
}

export function adminProxy(handoff: string | undefined, main = 19100, warm = 19140): ProxyOptions {
  return {
    // 字符串目标使代理为每个请求解析独立 URL。只在发出前选择一次，写请求不跨端口重试。
    target: `http://127.0.0.1:${main}`,
    changeOrigin: true,
    configure(server) {
      server.on("start", (_req, _res, target) => {
        if (target instanceof URL && warming(handoff)) target.port = String(warm);
      });
      // 让换版脚本根据实际连接核对路由，拒绝仅凭文件是否存在判断成功。
      server.on("proxyRes", response => {
        const port = response.socket.remotePort;
        response.headers["x-nexus-edge"] = port === warm ? "warm" : port === main ? "main" : "unknown";
      });
    },
  };
}
