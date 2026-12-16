import { useEffect, useState } from "react";
import { Button, Alert } from "antd";
import axios from "axios";
import type { OidcClient } from "oidc-client-ts";

export function Enterprise({
  accept,
}: {
  accept: (token: string) => Promise<void>;
}) {
  const [client, setup] = useState<OidcClient>();
  const [error, fail] = useState(false);
  const [busy, lock] = useState(false);
  useEffect(() => {
    const query = new URLSearchParams(location.search);
    const callback =
      query.has("state") && (query.has("code") || query.has("error"));
    const url = location.href;
    if (callback) history.replaceState(null, "", location.pathname);
    axios
      .get("/admin/v1/sso", { timeout: 6000 })
      .then(async ({ data }) => {
        if (!data.enabled) {
          if (callback) fail(true);
          return;
        }
        const {OidcClient, WebStorageStateStore}=await import("oidc-client-ts");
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
          if (!result.access_token || !result.id_token) throw Error();
          await accept("Bearer " + result.access_token);
        }
      })
      .catch(() => fail(true))
      .finally(() => lock(false));
  }, []);
  return (
    <>
      {client && (
        <Button
          block
          loading={busy}
          onClick={async () => {
            lock(true);
            try {
              const request = await client.createSigninRequest({
                nonce: crypto.randomUUID(),
              });
              location.assign(request.url);
            } catch {
              fail(true);
              lock(false);
            }
          }}
        >
          企业单点登录
        </Button>
      )}
      {error && (
        <Alert
          type="warning"
          message="企业登录不可用，请检查身份绑定或重新登录"
        />
      )}
    </>
  );
}
