import { preview } from "vite";
import { chromium } from "playwright";
import assert from "node:assert/strict";
const server = await preview({
  configFile: false,
  preview: {
    host: "127.0.0.1",
    port: 19258,
    strictPort: true,
    proxy: { "/admin/v1/": "http://127.0.0.1:19259" },
  },
});
const browser = await chromium.launch({ channel: "chrome", headless: true });
try {
  const casdoor = process.env.SSO_CASDOOR_USER;
  const page = await browser.newPage({ locale: "en-US" });
  page.setDefaultTimeout(30000);
  if (casdoor) {
    page.on("response", (response) => {
      const path = new URL(response.url()).pathname;
      if (
        [
          "/api/login",
          "/api/login/oauth/access_token",
          "/admin/v1/session",
        ].includes(path)
      )
        console.log(path, response.status());
    });
  }
  const root = "http://127.0.0.1:19258/";
  const api = root + "admin/v1/";
  let bearer;
  page.on("request", (r) => {
    if (
      r.url() === api + "session?bootstrap=true" &&
      r.headers().authorization?.startsWith("Bearer ")
    )
      bearer = r.headers().authorization;
  });
  await page.goto(root);
  await page.getByText("企业单点登录", { exact: true }).click();
  await page.locator("#username").fill(casdoor || "tester");
  assert.equal(
    new URL(page.url()).searchParams.get("code_challenge_method"),
    "S256",
  );
  await page.locator("#password").fill(process.env.SSO_PASSWORD);
  const exchanged = page.waitForResponse(
    (r) =>
      new URL(r.url()).pathname.endsWith(
        casdoor ? "/access_token" : "/token",
      ) && r.request().method() === "POST",
  );
  if (casdoor)
    await page.getByRole("button", { name: "Sign In", exact: true }).click();
  else await page.locator("#kc-login").click();
  const idToken = (await (await exchanged).json()).id_token;
  assert.ok(idToken);
  await page.getByText("运行只读", { exact: true }).waitFor();
  assert.ok(bearer);
  await page.setViewportSize({ width: 390, height: 900 });
  await page.reload();
  await page.getByText("运行只读", { exact: true }).waitFor();
  assert.equal(new URL(page.url()).search, "");
  const get = async (path, token = bearer) =>
    fetch(api + path, { headers: { Authorization: token } });
  assert.equal((await get("projects/1/overview")).status, 403);
  assert.equal(
    (await get("projects/" + process.env.SSO_PROJECT + "/overview")).status,
    200,
  );
  assert.equal((await get("tenancy", "Bearer invalid")).status, 401);
  // 同一签发方的 ID 令牌不能作为 API 访问令牌使用。
  assert.equal((await get("tenancy", "Bearer " + idToken)).status, 401);
  const headers = {
    Authorization:
      "Basic " +
      Buffer.from("admin:" + process.env.ADMIN_PASSWORD).toString("base64"),
    "X-Nexus": "console",
    "Content-Type": "application/json",
  };
  const revoked = await fetch(api + "tenancy/lab", {
    method: "POST",
    headers,
    body: JSON.stringify({ version: 2, action: "REMOVE", login: "external" }),
  });
  assert.equal(revoked.status, 200);
  assert.equal(
    (await get("projects/" + process.env.SSO_PROJECT + "/overview")).status,
    403,
  );
  await page.locator("input[autocomplete=username]").waitFor();
  console.log(
    (casdoor ? "Casdoor" : "Keycloak") +
      " PKCE, bearer, project isolation, immediate revocation and console logout OK",
  );
} finally {
  await browser.close();
  server.httpServer.close();
}
