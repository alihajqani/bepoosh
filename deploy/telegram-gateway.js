// Cloudflare Worker: the way to Telegram for a server that cannot reach api.telegram.org.
// Not a public proxy: it needs the secret, and passes only what this bot uses. Set GATEWAY_SECRET as a Secret
// of the Worker, and keep Workers Logs off: the address of a request contains the bot's token.
//
// Photos: the server's own connections to Cloudflare break after some 30 to 100 KB, the other direction works.
// So a request may name an address of the bot, on the same domain as this Worker:
//   x-body-from   fetch the body of this call there
//   x-deliver-to  leave the file there instead of returning it
const METHODS = new Set([
  "getMe", "getUpdates", "getFile", "sendMessage", "sendPhoto", "sendChatAction", "answerCallbackQuery",
  "deleteMessage",
]);
const CALL = /^\/bot[\w:-]+\/(\w+)$/;
const FILE = /^\/file\/bot[\w:-]+\/[\w./-]+$/;

const failed = (status, description) => Response.json({ ok: false, error_code: status, description }, { status });

// tg.example.com may use only https://something.example.com
function ours(address, host) {
  try {
    const url = new URL(address);
    return url.protocol === "https:" && url.hostname.endsWith(host.slice(host.indexOf(".")));
  } catch {
    return false;
  }
}

export default {
  async fetch(request, env) {
    const secret = env.GATEWAY_SECRET;
    if (!secret || request.headers.get("x-gateway-secret") !== secret) {
      return new Response("Unauthorized", { status: 401 });
    }
    const { pathname: path, hostname } = new URL(request.url);
    const call = request.method === "POST" && METHODS.has(CALL.exec(path)?.[1]);
    const file = request.method === "GET" && FILE.test(path);
    if (!call && !file) return new Response("Not found", { status: 404 });

    const from = call && request.headers.get("x-body-from");
    const to = file && request.headers.get("x-deliver-to");
    if ((from && !ours(from, hostname)) || (to && !ours(to, hostname))) return failed(400, "address not allowed");

    let body = call ? request.body : undefined;
    let type = call && request.headers.get("content-type");
    if (from) {
      const photo = await fetch(from, { method: "GET", headers: { "x-gateway-secret": secret }, cache: "no-store" });
      if (!photo.ok) return failed(502, `the bot did not hand over the photo: ${photo.status}`);
      body = await photo.arrayBuffer();
      type = photo.headers.get("content-type");
    }
    const answer = await fetch(`https://api.telegram.org${path}`, {
      method: request.method,
      headers: type ? { "content-type": type } : {},
      body,
      duplex: "half",
      cache: "no-store", // Cloudflare would otherwise keep a copy of customers' photos
    });
    if (to && answer.ok) {
      const taken = await fetch(to, {
        method: "POST", headers: { "x-gateway-secret": secret }, body: await answer.arrayBuffer(), cache: "no-store",
      });
      return taken.ok ? new Response("delivered") : failed(502, `the bot did not take the photo: ${taken.status}`);
    }
    const reply = new Response(answer.body, answer);
    reply.headers.set("cache-control", "no-store");
    return reply;
  },
};
