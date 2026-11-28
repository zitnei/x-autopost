// Cloudflare Worker: Discord buttons for the X posting bot.
//   POST /deliver       (from GitHub Actions) store options and post a Discord message with buttons
//   GET  /go/<id>       redirect to X's compose screen pre-filled with the stored text
//   POST /interactions  Discord button / modal events: ✏️ edit, 🔁 regenerate
import {
  ID_RE, MAX_OPTIONS, buildOptionsMessage, buildRegenPrompt, ensureUrl, extractTexts, extractUrl, intentUrl,
  isWithinLimit, newId, parseDrafts, timingSafeEqual, uniqueValid, verifySignature, weightedLength,
} from "./lib.js";

const DISCORD_API = "https://discord.com/api/v10";
const GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/";
const DEFAULT_MODEL = "gemini-2.5-flash";
const MODEL_RE = /^[a-z0-9.-]+$/;
const TEXT_TTL_SECONDS = 60 * 60 * 24 * 30;
const EPHEMERAL = 64;
const NO_MENTIONS = { parse: [] };

const jsonResponse = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "content-type": "application/json; charset=utf-8" },
});
const textResponse = (text, status) => new Response(text, {
  status, headers: { "content-type": "text/plain; charset=utf-8" },
});
const ephemeral = (content) => jsonResponse({ type: 4, data: { content, flags: EPHEMERAL, allowed_mentions: NO_MENTIONS } });

/** @param {object} env @param {string[]} texts @returns {Promise<string[]>} */
async function storeTexts(env, texts) {
  const ids = texts.map(() => newId());
  await Promise.all(texts.map((t, i) => env.TEXTS.put(ids[i], t, { expirationTtl: TEXT_TTL_SECONDS })));
  return ids;
}

/** @param {string} url @param {object} payload @param {Record<string,string>} [headers] */
async function postJson(url, payload, headers = {}) {
  const res = await fetch(url, {
    method: "POST", headers: { "content-type": "application/json", ...headers }, body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`${new URL(url).host} returned ${res.status}`);
  return res;
}

// ---------- GET /go/<id> ----------

async function handleGo(url, env) {
  const id = url.pathname.slice("/go/".length);
  if (!ID_RE.test(id)) return textResponse("Not found", 404);
  const text = await env.TEXTS.get(id);
  if (text === null) return textResponse("このリンクは期限切れです。Discord の「🔁 作り直す」を押してください。", 404);
  return Response.redirect(intentUrl(text), 302);
}

// ---------- POST /deliver ----------

function validDelivery(body) {
  const texts = body && body.texts;
  return Array.isArray(texts) && texts.length >= 1 && texts.length <= MAX_OPTIONS && texts.every(isWithinLimit);
}

async function handleDeliver(request, env, origin) {
  const auth = request.headers.get("Authorization") || "";
  if (!env.DELIVER_SECRET || !timingSafeEqual(auth, `Bearer ${env.DELIVER_SECRET}`)) {
    return jsonResponse({ ok: false, error: "unauthorized" }, 401);
  }
  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ ok: false, error: "invalid json" }, 400);
  }
  if (!validDelivery(body)) return jsonResponse({ ok: false, error: "texts must be 1-3 postable strings" }, 400);
  if (!/^\d+$/.test(env.DISCORD_CHANNEL_ID || "")) return jsonResponse({ ok: false, error: "channel not set" }, 500);
  const title = typeof body.title === "string" && body.title.trim() ? body.title.trim().slice(0, 100) : "投稿の時間です";
  const ids = await storeTexts(env, body.texts);
  try {
    await postJson(`${DISCORD_API}/channels/${env.DISCORD_CHANNEL_ID}/messages`,
      buildOptionsMessage(title, body.texts, ids, origin), { Authorization: `Bot ${env.DISCORD_BOT_TOKEN}` });
  } catch (err) {
    console.error("deliver failed", err);
    return jsonResponse({ ok: false, error: "discord send failed" }, 502);
  }
  return jsonResponse({ ok: true });
}

// ---------- POST /interactions ----------

function editModal(text) {
  return {
    custom_id: "editmodal",
    title: "投稿を編集",
    components: [{
      type: 1,
      components: [{
        type: 4, custom_id: "text", label: "投稿する文章（日本語は140文字まで）", style: 2,
        value: text, min_length: 1, max_length: 1000, required: true,
      }],
    }],
  };
}

async function generateVariants(env, texts) {
  if (!env.GEMINI_API_KEY) throw new Error("GEMINI_API_KEY is not set");
  const model = MODEL_RE.test(env.GEMINI_MODEL || "") ? env.GEMINI_MODEL : DEFAULT_MODEL;
  const res = await postJson(`${GEMINI_URL}${model}:generateContent`, {
    contents: [{ parts: [{ text: buildRegenPrompt(texts) }] }],
    generationConfig: { responseMimeType: "application/json", temperature: 1.0 },
  }, { "x-goog-api-key": env.GEMINI_API_KEY });
  const link = extractUrl(texts);
  return uniqueValid(parseDrafts(await res.json()).map((d) => ensureUrl(d, link)));
}

async function regenerateFollowup(interaction, env, texts, origin) {
  const followupUrl = `${DISCORD_API}/webhooks/${env.DISCORD_APPLICATION_ID}/${interaction.token}`;
  try {
    const fresh = await generateVariants(env, texts);
    if (fresh.length === 0) throw new Error("no postable drafts");
    const ids = await storeTexts(env, fresh);
    await postJson(followupUrl, buildOptionsMessage("作り直した案", fresh, ids, origin));
  } catch (err) {
    console.error("regenerate failed", err);
    await postJson(followupUrl, {
      content: "作り直せませんでした。少し時間をおいて、もう一度「🔁 作り直す」を押してください。",
      flags: EPHEMERAL, allowed_mentions: NO_MENTIONS,
    }).catch((e) => console.error("followup failed", e));
  }
}

function handleButton(interaction, env, ctx, origin) {
  const customId = String(interaction.data?.custom_id ?? "");
  const texts = extractTexts(interaction.message);
  if (customId.startsWith("edit:")) {
    const index = Number(customId.slice("edit:".length));
    if (!Number.isInteger(index) || texts[index] === undefined) return ephemeral("編集する文章が見つかりませんでした");
    return jsonResponse({ type: 9, data: editModal(texts[index]) });
  }
  if (customId === "regen") {
    if (texts.length === 0) return ephemeral("作り直す元の文章が見つかりませんでした");
    ctx.waitUntil(regenerateFollowup(interaction, env, texts, origin));
    return jsonResponse({ type: 5 }); // "考え中…" を表示し、あとで結果を送る
  }
  return ephemeral("未対応のボタンです");
}

async function handleModal(interaction, env, origin) {
  if (interaction.data?.custom_id !== "editmodal") return ephemeral("未対応の操作です");
  const field = (interaction.data.components || []).flatMap((row) => row.components || [])
    .find((c) => c.custom_id === "text");
  const text = typeof field?.value === "string" ? field.value.trim() : "";
  if (!isWithinLimit(text)) {
    return ephemeral(`文字数オーバーです（${weightedLength(text)}/280）。短くしてもう一度「✏️ 編集」してください。`);
  }
  const ids = await storeTexts(env, [text]);
  return jsonResponse({ type: 4, data: buildOptionsMessage("編集した投稿", [text], ids, origin) });
}

async function handleInteraction(request, env, ctx, origin) {
  const raw = await request.text();
  const ok = await verifySignature(env.DISCORD_PUBLIC_KEY, request.headers.get("X-Signature-Ed25519"),
    request.headers.get("X-Signature-Timestamp"), raw);
  if (!ok) return textResponse("invalid request signature", 401);
  let interaction;
  try {
    interaction = JSON.parse(raw);
  } catch {
    return textResponse("bad request", 400);
  }
  if (interaction.type === 1) return jsonResponse({ type: 1 }); // PING
  const userId = interaction.member?.user?.id ?? interaction.user?.id;
  if (env.DISCORD_OWNER_ID && userId !== env.DISCORD_OWNER_ID) return ephemeral("このボタンは持ち主だけが使えます");
  if (interaction.type === 3) return handleButton(interaction, env, ctx, origin);
  if (interaction.type === 5) return handleModal(interaction, env, origin);
  return ephemeral("未対応の操作です");
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    try {
      if (request.method === "GET" && url.pathname.startsWith("/go/")) return await handleGo(url, env);
      if (request.method === "POST" && url.pathname === "/deliver") return await handleDeliver(request, env, url.origin);
      if (request.method === "POST" && url.pathname === "/interactions") {
        return await handleInteraction(request, env, ctx, url.origin);
      }
      return textResponse("Not found", 404);
    } catch (err) {
      console.error("unhandled error", err);
      return textResponse("Internal error", 500);
    }
  },
};
