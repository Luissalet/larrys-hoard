"use strict";
const http = require("node:http");
const crypto = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");

function repoKey(dir) {
  const canonical = process.platform === "win32" ? dir.toLowerCase() : dir;
  return crypto.createHash("sha256").update(canonical).digest("hex");
}

async function listen({dir, registry, model, budget, count, complete}) {
  const key = crypto.randomBytes(32).toString("hex");
  const file = path.join(registry, repoKey(dir) + ".json");
  const jobs = new Set();
  const server = http.createServer(async (req, res) => {
    const answer = (status, data) => {
      if (!res.destroyed && !res.headersSent) {
        res.writeHead(status, {"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store"});
        res.end(JSON.stringify(data));
      }
    };
    const auth = Buffer.from(req.headers.authorization || "");
    const expected = Buffer.from("Bearer " + key);
    if (req.headers.origin || req.headers.host !== "127.0.0.1:" + server.address().port ||
        auth.length !== expected.length || !crypto.timingSafeEqual(auth,expected)) {
      answer(403,{error:"Conexión local no autorizada."}); return;
    }
    if (req.method === "GET" && req.url === "/model") {
      answer(200,{id:model.id,name:model.name,vendor:model.vendor,maxInputTokens:model.maxInputTokens,inputTokenBudget:budget()}); return;
    }
    if (req.method !== "POST" || !["/turn", "/count"].includes(req.url) || req.headers["content-type"] !== "application/json") {
      answer(404,{error:"Operación desconocida."}); return;
    }
    const abort = new AbortController();
    const timeout = setTimeout(() => abort.abort(), 180000);
    res.on("close", () => abort.abort());
    jobs.add(abort);
    try {
      const chunks = []; let bytes = 0;
      for await (const chunk of req) {
        bytes += chunk.length;
        if (bytes > 300000) { answer(413,{error:"El contexto supera el presupuesto del puesto."}); return; }
        chunks.push(chunk);
      }
      let body;
      try { body = JSON.parse(Buffer.concat(chunks).toString("utf8")); }
      catch { answer(400,{error:"JSON no válido."}); return; }
      if (!body || typeof body.prompt !== "string" || !body.prompt.trim()) {
        answer(400,{error:"Falta el encargo."}); return;
      }
      if (body.model && body.model !== model.id) {
        answer(409,{error:"El modelo solicitado difiere del conectado en VS Code. Elige el mismo ID en el editor."}); return;
      }
      if (req.url === "/count") {
        answer(200,{inputTokens:await count(body.prompt),model:model.id}); return;
      }
      const result = await complete(body.prompt,abort.signal,body.spentInputTokens);
      answer(200,{...result,model:model.id});
    } catch (e) {
      answer(422,{error:String(e.message || e).slice(0,450)});
    } finally {
      clearTimeout(timeout); jobs.delete(abort);
    }
  });
  await new Promise((resolve,reject) => { server.once("error",reject); server.listen(0,"127.0.0.1",resolve); });
  const port = server.address().port;
  const scratch = file + "." + crypto.randomUUID() + ".tmp";
  try {
    await fs.mkdir(registry,{recursive:true,mode:0o700});
    await fs.writeFile(scratch,JSON.stringify({port,key,model:model.id}),{mode:0o600,flag:"wx"});
    await fs.rename(scratch,file);
  } catch (e) {
    server.close(); await fs.rm(scratch,{force:true}); throw e;
  }
  return {port, async close() {
    for (const job of jobs) job.abort();
    server.close(); server.closeAllConnections?.();
    try {
      if (JSON.parse(await fs.readFile(file,"utf8")).key === key) await fs.unlink(file);
    } catch (e) { if (e.code !== "ENOENT") throw e; }
  }};
}
module.exports = {listen,repoKey};

