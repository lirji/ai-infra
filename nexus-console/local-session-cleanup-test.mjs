// 只使用虚构的浏览器事件和内存请求处理器，不能接入任何真实站点。
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { localSessionCleanup } from "./local-session-cleanup.mjs";

const native="http://127.0.0.1:19104", docker="http://127.0.0.1:19204";
const path="/admin/v1/session";
const fake="a".repeat(48), secret="b".repeat(48);
function fixture() {
  const browser=new EventEmitter();
  browser.close=async()=>{};
  const close=localSessionCleanup(browser);
  const context=new EventEmitter();
  browser.emit("context",context);
  return {
    close,
    issued(url,cookie="nexus_sid_"+fake+"="+secret+"; HttpOnly",method="POST",status=200) {
      context.emit("response",{
        url:()=>url, status:()=>status, request:()=>({method:()=>method}),
        headerValues:async()=>[cookie],
      });
    },
  };
}

const real=globalThis.fetch;
try {
  const requests=[];
  let deleted=false;
  globalThis.fetch=async(url,options)=>{
    assert.equal(options.redirect,"error");
    assert.equal(options.headers["X-Nexus"],"console");
    assert.equal(options.headers.Authorization,"Nexus "+fake);
    assert.equal(options.headers.Cookie,"nexus_sid_"+fake+"="+secret);
    requests.push([options.method,url]);
    if (options.method==="DELETE") {
      assert.equal(url,docker+path);
      deleted=true;
      return new Response(null,{status:204});
    }
    return new Response(null,{status:deleted||url.startsWith(native)?401:200});
  };
  const test=fixture();
  test.issued("https://example.invalid"+path);
  test.issued("http://127.0.0.1:19100"+path);
  test.issued(native+path+"/bad");
  test.issued(native+path,undefined,"GET");
  test.issued(native+path,undefined,"POST",403);
  test.issued(native+path+"?bootstrap=true");
  test.issued(docker+path);
  assert.equal(await test.close(),1);
  assert.deepEqual(requests,[["GET",native+"/admin/v1/identity"],["GET",docker+"/admin/v1/identity"],
                             ["DELETE",docker+path],["GET",docker+"/admin/v1/identity"]]);
  const failed=fixture();
  failed.issued(docker+path,"malformed");
  failed.issued(native+path);
  globalThis.fetch=async()=>{throw Error(secret)};
  await assert.rejects(failed.close(),error=>error.message.includes("2 个")&&!error.message.includes(secret));
  console.log("PASS local test sessions, exact origin, one revocation, replay denial, redacted errors");
} finally {
  globalThis.fetch=real;
}
