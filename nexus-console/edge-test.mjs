// 两个临时回环上游。每次请求只允许选中其一，切换期间绝不补发已接收的写入。
import assert from "node:assert/strict";
import { mkdtemp, rm, symlink, unlink, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { preview } from "vite";
import { adminProxy } from "./edge-proxy.ts";

const root = await mkdtemp(join(tmpdir(), "nexus-edge-"));
const handoff = join(root,"warm");
const id = String(process.pid);
const active = handoff+".active";
const writes = [];
const servers = [];
let vite;
const accepted = Promise.withResolvers(), release = Promise.withResolvers();
async function backend(slot) {
  const server = createServer(async (req,res) => {
    if (req.method==="POST") {
      let body="";
      for await (const chunk of req) body+=chunk;
      writes.push([slot,body]);
      if (body==="disconnect") return req.socket.destroy();
      accepted.resolve();
      await release.promise;
    }
    res.setHeader("X-Nexus-Edge","spoof");
    res.end(slot+" "+req.url);
  });
  servers.push(server);
  await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
  return server.address().port;
}

try {
  const admin = adminProxy(handoff,await backend("main"),await backend("warm"));
  vite=await preview({root,configFile:false,logLevel:"silent",build:{outDir:root},
    preview:{host:"127.0.0.1",port:0,proxy:{"/admin/v1/":admin}}});
  const path="/admin/v1/session?bootstrap=true";
  const url="http://127.0.0.1:"+vite.httpServer.address().port+path;
  async function check(slot,body) {
    const response=await fetch(url,{method:body?"POST":"GET",body,headers:{"X-Nexus-Edge":"spoof"},signal:AbortSignal.timeout(4500)});
    assert.equal(response.status,200);
    assert.equal(response.headers.get("x-nexus-edge"),slot);
    assert.equal(await response.text(),slot+" "+path);
  }
  await writeFile(handoff+".pid",id);
  await check("main");
  await symlink(handoff+".pid",active);
  await check("main");
  await unlink(active);
  await writeFile(active,"123");
  await check("main");
  await writeFile(active,id);
  const pending=check("warm","one");
  await Promise.race([accepted.promise,pending]);
  await unlink(active);
  await Promise.all(Array.from({length:40},()=>check("main")));
  release.resolve();
  await pending;
  await writeFile(active,id);
  await Promise.all(Array.from({length:40},()=>check("warm")));
  const error=await fetch(url,{method:"POST",body:"disconnect",signal:AbortSignal.timeout(4500)});
  assert.equal(error.status,500);
  await error.text();
  await unlink(active);
  await check("main");
  assert.deepEqual(writes,[["warm","one"],["warm","disconnect"]]);
  console.log("PASS Vite edge cutover, stale marker, concurrent requests and no write replay");
} finally {
  release.resolve();
  await vite?.close();
  for (const server of servers) server.close();
  await rm(root,{recursive:true,force:true});
}
