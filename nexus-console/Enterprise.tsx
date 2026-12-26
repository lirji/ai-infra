import { useEffect, useState, type ReactNode } from "react";
import { Button, Alert, Spin } from "antd";
import axios from "axios";
import { consoleHome, exitVersion, issuer, pending, type Method } from "./SignOut";
import type { OidcClient } from "oidc-client-ts";

export function Enterprise({
  accept, localForm, error, paused, switchAccount,
}: {
  accept: (token: string, method: Method) => Promise<void>;
  localForm: (emergency: boolean) => ReactNode;
  error: string;
  paused: boolean;
  switchAccount: () => void;
}) {
  const signedOut = paused || new URLSearchParams(location.search).has("signedOut");
  const [client, setup] = useState<OidcClient>();
  const [mode, setMode] = useState<"waiting"|"local"|"primary"|"emergency"|"offline">("waiting");
  const [failed, fail] = useState(false);
  const [reason, explain] = useState("");
  const [busy, lock] = useState(false);

  async function begin(c: OidcClient) {
    lock(true);
    fail(false);
    explain("");
    try {
      const version = exitVersion();
      if (pending(version)) throw Error();
      const request = await c.createSigninRequest({
        nonce: crypto.randomUUID(),
        prompt: sessionStorage.getItem("nexus.return")?"login":undefined,
        state: {route: location.hash, version},
      });
      if (exitVersion() !== version) throw Error();
      location.replace(request.url);
    } catch {
      fail(true);
      lock(false);
    }
  }

  useEffect(() => {
    const query = new URLSearchParams(location.search);
    const callback = query.has("state") && (query.has("code") || query.has("error"));
    const url = location.href;
    // 立即移除授权参数。即使后续请求失败，刷新也应留在发起登录的站点。
    if (callback) history.replaceState(null, "", consoleHome);
    let establishing = false;
    if (!callback && query.get("emergency") === "1") {
      setMode("emergency");
      return;
    }
    // 在已配置统一登录的本机入口并行获取客户端代码，签发方仍须通过后端配置校验。
    const preload=callback||/^http:\/\/127\.0\.0\.1:19[12]04$/.test(location.origin)
      ? import("oidc-client-ts").catch(()=>null) : undefined;
    const controller=new AbortController();
    axios.get("/admin/v1/sso", { timeout: 6000, signal:controller.signal }).then(async ({ data }) => {
      if (typeof data.enabled !== "boolean") throw Error();
      const primary = data.enabled && data.primary === "casdoor";
      if (primary && (data.issuer !== issuer || data.client !== "nexus-console")) throw Error();
      setMode(primary ? "primary" : "local");
      if (!data.enabled) {
        if (callback) fail(true);
        return;
      }
      const {OidcClient, WebStorageStateStore}=await preload ?? await import("oidc-client-ts");
      if(controller.signal.aborted)return;
      const c = new OidcClient({
        authority: data.issuer,
        client_id: data.client,
        redirect_uri: location.origin + "/",
        response_type: "code",
        scope: data.scope,
        disablePKCE: false,
        stateStore: new WebStorageStateStore({ store: sessionStorage }),
        loadUserInfo: false,
      });
      setup(c);
      if (callback) {
        lock(true);
        const result = await c.processSigninResponse(url);
        if(controller.signal.aborted)return;
        if (!result.access_token || !result.id_token) throw Error();
        // 只恢复本标签页在授权前保存的站内路由，忽略地址栏中的外部跳转参数。
        const state = result.userState as {route?: string; version?: string} | undefined;
        if (primary && (pending(exitVersion()) || (state?.version ?? "") !== exitVersion())) throw Error();
        if (typeof state?.route === "string" && state.route.startsWith("#/"))
          history.replaceState(null, "", consoleHome + state.route);
        establishing = true;
        await accept("Bearer " + result.access_token, primary ? "casdoor" : "oidc");
        lock(false);
      } else if (primary && !signedOut) {
        await begin(c);
      }
    }).catch((e) => {
      if(controller.signal.aborted)return;
      const code=axios.isAxiosError(e)?e.response?.status:undefined;
      if(code===403)explain("此账号没有有效项目权限，可切换账号或联系管理员。");
      else if(establishing && code===503)explain("控制台暂时无法建立会话，请稍后重新登录。");
      else if(code===503||code===429)explain("认证服务繁忙，请稍后重新登录。");
      setMode(m => m === "waiting" ? "offline" : m);
      fail(true);
      lock(false);
    });
    return ()=>controller.abort();
  }, []);

  if (mode === "waiting") return <Spin aria-label="正在检查登录方式" />;
  if (mode === "emergency") return <>
    <h1>应急管理员登录</h1>
    <p>仅限本机管理员在统一登录不可用时使用。</p>
    {localForm(true)}
    <small><a href={consoleHome}>返回统一登录</a></small>
  </>;
  const primary = mode !== "local";
  return <>
    <h1>{primary ? "统一身份登录" : "登录推理控制台"}</h1>
    <p>{primary ? busy ? "正在连接 Casdoor…" : signedOut && !error
      ? "已退出登录。请重新登录或切换账号。" : "使用 Casdoor 身份访问已授权的项目。"
      : "管理模型发布、访问凭证与请求用量"}</p>
    {!primary && localForm(false)}
    {primary && error && <Alert type="error" message={error}/>}
    {failed && <Alert type="warning" message={mode === "offline" ? "无法获取登录方式，请检查管理服务" : reason||"企业登录未完成，请重试或联系管理员检查身份绑定与项目权限"}/>}
    {client && <Button block type={primary ? "primary" : "default"} size="large"
      loading={busy} onClick={() => begin(client)}>
      {primary ? "使用 Casdoor 登录" : "企业单点登录"}
    </Button>}
    {mode==="primary" && !busy && (failed||error) &&
      <Button block onClick={switchAccount}>切换账号</Button>}
    {!client && failed && <Button block onClick={() => location.reload()}>重新连接</Button>}
    <small>{primary ? <a href="/?emergency=1">应急管理员登录</a> : "租户账号请使用管理员分配的凭证"}</small>
  </>;
}
