// Run: node --test worker/test
import { test, describe, beforeEach } from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import {
  buildOptionsMessage, extractTexts, intentUrl, isWithinLimit, parseDrafts, weightedLength,
} from "../src/lib.js";

const BASE = "https://xbot.example.workers.dev";
const URL_IN_TEXT = "https://github.com/zitnei/game";

// ---------- helpers ----------

function hex(bytes) {
  return Buffer.from(bytes).toString("hex");
}

async function makeKeys() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const pub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  return { pair, publicKeyHex: hex(pub) };
}

function fakeKv() {
  const store = new Map();
  return {
    store,
    async get(key) { return store.has(key) ? store.get(key) : null; },
    async put(key, value) { store.set(key, value); },
  };
}

function installFetch(handler) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), init, body: init.body ? JSON.parse(init.body) : null });
    return handler(String(url), init);
  };
  return calls;
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: { "content-type": "application/json" } });
}

function gemini(texts) {
  return json({ candidates: [{ content: { parts: [{ text: JSON.stringify(texts) }] } }] });
}

let keys;
let env;
let pending;
const ctx = { waitUntil: (p) => pending.push(p) };

async function signedInteraction(payload, { badSignature = false } = {}) {
  const body = JSON.stringify(payload);
  const timestamp = String(Math.floor(Date.now() / 1000));
  const sig = new Uint8Array(await crypto.subtle.sign("Ed25519", keys.pair.privateKey,
    new TextEncoder().encode(timestamp + body)));
  if (badSignature) sig[0] ^= 0xff;
  return new Request(`${BASE}/interactions`, {
    method: "POST",
    headers: { "X-Signature-Ed25519": hex(sig), "X-Signature-Timestamp": timestamp },
    body,
  });
}

function optionsMessage(texts) {
  return { embeds: texts.map((t, i) => ({ title: `案${i + 1}`, description: t })) };
}

beforeEach(async () => {
  keys = keys || await makeKeys();
  pending = [];
  env = {
    TEXTS: fakeKv(),
    DISCORD_PUBLIC_KEY: keys.publicKeyHex,
    DISCORD_APPLICATION_ID: "app123",
    DISCORD_BOT_TOKEN: "bot-token",
    DISCORD_CHANNEL_ID: "555",
    DISCORD_OWNER_ID: "",
    DELIVER_SECRET: "s".repeat(32),
    GEMINI_API_KEY: "gem-key",
  };
});

// ---------- pure helpers ----------

describe("lib", () => {
  test("weighted length counts Japanese as 2 and URLs as 23", () => {
    assert.equal(weightedLength("hello"), 5);
    assert.equal(weightedLength("こんにちは"), 10);
    assert.equal(weightedLength(`see ${URL_IN_TEXT}/very/long`), 4 + 23);
    assert.ok(isWithinLimit("あ".repeat(140)));
    assert.ok(!isWithinLimit("あ".repeat(141)));
    assert.ok(!isWithinLimit("   "));
  });

  test("intent URL round-trips text", () => {
    const text = "公開しました！ #個人開発 & more+1\n2行目";
    const url = new URL(intentUrl(text));
    assert.equal(url.origin + url.pathname, "https://x.com/intent/post");
    assert.equal(url.searchParams.get("text"), text);
  });

  test("options message has a link + edit row per option and a regenerate row", () => {
    const msg = buildOptionsMessage("投稿の時間です", ["A", "B", "C"], ["id1", "id2", "id3"], BASE);
    assert.equal(msg.embeds.length, 3);
    assert.equal(msg.components.length, 4);
    assert.equal(msg.components[0].components[0].url, `${BASE}/go/id1`);
    assert.equal(msg.components[1].components[1].custom_id, "edit:1");
    assert.equal(msg.components[3].components[0].custom_id, "regen");
    for (const row of msg.components) {
      for (const button of row.components) {
        if (button.url) assert.ok(button.url.length <= 512);
        assert.ok(button.label.length <= 80);
      }
    }
  });

  test("parseDrafts handles code fences and rejects garbage", () => {
    const fenced = { candidates: [{ content: { parts: [{ text: '```json\n["a", " b "]\n```' }] } }] };
    assert.deepEqual(parseDrafts(fenced), ["a", "b"]);
    assert.throws(() => parseDrafts({ candidates: [] }));
  });

  test("extractTexts reads option embeds", () => {
    assert.deepEqual(extractTexts(optionsMessage(["x", "y"])), ["x", "y"]);
    assert.deepEqual(extractTexts({}), []);
  });
});

// ---------- /go redirect ----------

describe("GET /go", () => {
  test("redirects to X compose with the stored text", async () => {
    await env.TEXTS.put("abcdefgh12", "こんにちは");
    const res = await worker.fetch(new Request(`${BASE}/go/abcdefgh12`), env, ctx);
    assert.equal(res.status, 302);
    assert.equal(new URL(res.headers.get("location")).searchParams.get("text"), "こんにちは");
  });

  test("unknown or malformed ids return 404", async () => {
    for (const path of ["/go/zzzzzzzzzz", "/go/../../etc", "/go/a"]) {
      const res = await worker.fetch(new Request(`${BASE}${path}`), env, ctx);
      assert.equal(res.status, 404, path);
    }
  });
});

// ---------- /deliver ----------

describe("POST /deliver", () => {
  const deliver = (body, secret = env.DELIVER_SECRET) => new Request(`${BASE}/deliver`, {
    method: "POST",
    headers: { Authorization: `Bearer ${secret}`, "content-type": "application/json" },
    body: JSON.stringify(body),
  });

  test("rejects a wrong secret", async () => {
    const calls = installFetch(() => json({}));
    const res = await worker.fetch(deliver({ title: "t", texts: ["a"] }, "wrong"), env, ctx);
    assert.equal(res.status, 401);
    assert.equal(calls.length, 0);
  });

  test("stores texts and posts a message with buttons", async () => {
    const calls = installFetch(() => json({ id: "m1" }));
    const res = await worker.fetch(deliver({ title: "定時の投稿", texts: ["A", "B", "C"] }), env, ctx);
    assert.equal(res.status, 200);
    assert.equal(env.TEXTS.store.size, 3);
    assert.equal(calls[0].url, "https://discord.com/api/v10/channels/555/messages");
    assert.equal(calls[0].init.headers.Authorization, "Bot bot-token");
    assert.equal(calls[0].body.components.length, 4);
    assert.match(calls[0].body.content, /定時の投稿/);
  });

  test("rejects invalid texts", async () => {
    installFetch(() => json({}));
    for (const texts of [[], ["あ".repeat(200)], [1], ["a", "b", "c", "d"]]) {
      const res = await worker.fetch(deliver({ title: "t", texts }), env, ctx);
      assert.equal(res.status, 400, JSON.stringify(texts).slice(0, 30));
    }
  });
});

// ---------- /interactions ----------

describe("POST /interactions", () => {
  test("rejects a bad signature", async () => {
    const res = await worker.fetch(await signedInteraction({ type: 1 }, { badSignature: true }), env, ctx);
    assert.equal(res.status, 401);
  });

  test("answers PING", async () => {
    const res = await worker.fetch(await signedInteraction({ type: 1 }), env, ctx);
    assert.deepEqual(await res.json(), { type: 1 });
  });

  test("edit button opens a modal pre-filled with that option", async () => {
    const payload = { type: 3, token: "tok", data: { custom_id: "edit:1" },
      message: optionsMessage(["案A", "案B"]), member: { user: { id: "u1" } } };
    const body = await (await worker.fetch(await signedInteraction(payload), env, ctx)).json();
    assert.equal(body.type, 9);
    assert.equal(body.data.components[0].components[0].value, "案B");
  });

  test("modal submit returns the edited text with an open-in-X button", async () => {
    const payload = { type: 5, token: "tok", member: { user: { id: "u1" } },
      data: { custom_id: "editmodal", components: [{ components: [{ custom_id: "text", value: "直した文章" }] }] } };
    const body = await (await worker.fetch(await signedInteraction(payload), env, ctx)).json();
    assert.equal(body.type, 4);
    assert.equal(body.data.embeds[0].description, "直した文章");
    const link = body.data.components[0].components[0].url;
    const id = link.split("/go/")[1];
    assert.equal(await env.TEXTS.get(id), "直した文章");
  });

  test("modal submit rejects text over the limit", async () => {
    const payload = { type: 5, token: "tok", member: { user: { id: "u1" } },
      data: { custom_id: "editmodal", components: [{ components: [{ custom_id: "text", value: "あ".repeat(141) }] }] } };
    const body = await (await worker.fetch(await signedInteraction(payload), env, ctx)).json();
    assert.equal(body.type, 4);
    assert.equal(body.data.flags, 64);
    assert.match(body.data.content, /282/);
  });

  test("regenerate defers, then posts 3 new options that keep the URL", async () => {
    const calls = installFetch((url) => (url.includes("generativelanguage")
      ? gemini(["新案1", "新案2", "新案3"]) : json({ id: "f1" })));
    const payload = { type: 3, token: "tok", data: { custom_id: "regen" }, member: { user: { id: "u1" } },
      message: optionsMessage([`元の案\n${URL_IN_TEXT}`]) };
    const body = await (await worker.fetch(await signedInteraction(payload), env, ctx)).json();
    assert.equal(body.type, 5);
    await Promise.all(pending);
    const gem = calls.find((c) => c.url.includes("generativelanguage"));
    assert.equal(gem.init.headers["x-goog-api-key"], "gem-key");
    assert.ok(!gem.url.includes("gem-key"));
    const followup = calls.find((c) => c.url.includes("/webhooks/app123/tok"));
    assert.equal(followup.body.embeds.length, 3);
    assert.ok(followup.body.embeds.every((e) => e.description.endsWith(URL_IN_TEXT)));
  });

  test("regenerate reports AI failure instead of crashing", async () => {
    const calls = installFetch((url) => (url.includes("generativelanguage") ? json({}, 500) : json({})));
    const payload = { type: 3, token: "tok", data: { custom_id: "regen" }, member: { user: { id: "u1" } },
      message: optionsMessage(["元の案"]) };
    await worker.fetch(await signedInteraction(payload), env, ctx);
    await Promise.all(pending);
    const followup = calls.find((c) => c.url.includes("/webhooks/app123/tok"));
    assert.match(followup.body.content, /作り直せませんでした/);
  });

  test("only the owner can press buttons when DISCORD_OWNER_ID is set", async () => {
    env.DISCORD_OWNER_ID = "owner";
    const payload = { type: 3, token: "tok", data: { custom_id: "regen" }, member: { user: { id: "stranger" } },
      message: optionsMessage(["x"]) };
    const body = await (await worker.fetch(await signedInteraction(payload), env, ctx)).json();
    assert.equal(body.type, 4);
    assert.equal(body.data.flags, 64);
    assert.equal(pending.length, 0);
  });
});
