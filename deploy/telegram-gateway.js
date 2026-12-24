// Cloudflare Worker: the way to Telegram for a server that cannot reach api.telegram.org.
// Not a public proxy: it needs the secret, and passes only what this bot uses. Set GATEWAY_SECRET as a Secret
// of the Worker, and keep Workers Logs off: the address of a request contains the bot's token.
const METHODS = new Set([
  "getMe", "getUpdates", "getFile", "sendMessage", "sendPhoto", "sendChatAction", "answerCallbackQuery",
  "deleteMessage",
]);
const CALL = /^\/bot[\w:-]+\/(\w+)$/;
const FILE = /^\/file\/bot[\w:-]+\/[\w./-]+$/;

export default {
  async fetch(request, env) {
    if (!env.GATEWAY_SECRET || request.headers.get("x-gateway-secret") !== env.GATEWAY_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }
    const path = new URL(request.url).pathname;
    const call = request.method === "POST" && METHODS.has(CALL.exec(path)?.[1]);
    const file = request.method === "GET" && FILE.test(path);
    if (!call && !file) return new Response("Not found", { status: 404 });

    const type = request.headers.get("content-type");
    const answer = await fetch(`https://api.telegram.org${path}`, {
      method: request.method,
      headers: call && type ? { "content-type": type } : {},
      body: call ? request.body : undefined,
      duplex: "half",
      cache: "no-store", // Cloudflare would otherwise keep a copy of customers' photos
    });
    const reply = new Response(answer.body, answer);
    reply.headers.set("cache-control", "no-store");
    return reply;
  },
};
