// 只有本机双控制台共用这个独立的 Casdoor。其他 OIDC 及本地密码会话不参与联动。
export const issuer = "http://127.0.0.1:18190";
export const dockerEntry = location.origin === "http://127.0.0.1:19204";
export const consoleHome = dockerEntry ? "/?standby=1" : "/";
const daily = dockerEntry || location.origin === "http://127.0.0.1:19104";
const marker = "nexus_sso_exit";
export type Method = "casdoor" | "local" | "oidc";

// 两个端口不共享 Web Storage。只用随机变更标记通知退出，不携带用户信息或凭据。
export function exitVersion(): string {
  if (!daily) return "";
  return document.cookie.split("; ").find(v => v.startsWith(marker+"="))?.slice(marker.length+1) ?? "";
}

function mark(value: string) {
  document.cookie = marker+"="+value+"; Path=/; SameSite=Strict; Max-Age=86400";
}

export function watchExit(notify: () => void) {
  if (!daily) return () => {};
  const store = window.cookieStore;
  store?.addEventListener("change", notify);
  const poll = store ? undefined : window.setInterval(notify, 1000);
  window.addEventListener("focus", notify);
  document.addEventListener("visibilitychange", notify);
  return () => {
    store?.removeEventListener("change", notify);
    clearInterval(poll);
    window.removeEventListener("focus", notify);
    document.removeEventListener("visibilitychange", notify);
  };
}

export const pending = (version: string) => version.startsWith("pending-");
export function beginExit() {
  const version = "pending-"+crypto.randomUUID();
  mark(version);
  return version;
}

// 旧版标签页没有登录方式标记。仅对本机已切换统一登录的入口兼容旧会话。
export function sharedSession() {
  const method = sessionStorage.getItem("nexus.method");
  return daily && (method === "casdoor" || !method);
}

export function staleSession(version: string) {
  return !!version && sharedSession() && sessionStorage.getItem("nexus.exit") !== version;
}

export function clearConsole() {
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith("nexus.") || key.startsWith("incident/") || key.startsWith("oidc."))
      sessionStorage.removeItem(key);
  }
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("nexus.layout.") || key === "ops.dark") localStorage.removeItem(key);
    }
  } catch { /* 浏览器可能拒绝持久存储，不阻断会话撤销。 */ }
}

// 先注销 Nexus。Casdoor 注销会使访问令牌失效，之后网关无法再验证原会话。
export async function revoke(auth: string) {
  const response = await fetch("/admin/v1/session", {
    method: "DELETE", headers: {Authorization: auth, "X-Nexus":"console"},
    keepalive: true, redirect: "error", signal: AbortSignal.timeout(6000),
  });
  if (response.status !== 204 && response.status !== 401) throw Error();
}

export async function endCasdoor(version: string) {
  if (!daily || !pending(version) || exitVersion() !== version) return;
  const response = await fetch(issuer+"/api/logout", {
    method: "POST", credentials: "include", keepalive: true, redirect: "error",
    cache: "no-store", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(6000),
  });
  if (!response.ok || (await response.json()).status !== "ok") throw Error();
  if (exitVersion() === version) mark(version.replace("pending-", "done-"));
}
