// Pure helpers for the Discord button worker (no I/O, easy to test).

export const MAX_WEIGHT = 280;
export const MAX_OPTIONS = 3;
export const ID_RE = /^[A-Za-z0-9_-]{8,40}$/;
const URL_WEIGHT = 23; // X shortens every URL to t.co (23)
const URL_RE = /https?:\/\/\S+/g;
const INTENT_URL = "https://x.com/intent/post";
const LIGHT_RANGES = [[0, 4351], [8192, 8205], [8208, 8223], [8242, 8247]];
const FENCE_RE = /^```(?:json)?\s*|\s*```$/g;

/** @param {number} codePoint @returns {number} */
function charWeight(codePoint) {
  return LIGHT_RANGES.some(([lo, hi]) => codePoint >= lo && codePoint <= hi) ? 1 : 2;
}

/** @param {string} text @returns {number} */
function plainWeight(text) {
  let total = 0;
  for (const ch of text) total += charWeight(ch.codePointAt(0));
  return total;
}

/** X's weighted length: CJK/emoji = 2, Latin = 1, any URL = 23. @param {string} text @returns {number} */
export function weightedLength(text) {
  const normalized = text.normalize("NFC");
  let total = 0;
  let pos = 0;
  for (const match of normalized.matchAll(URL_RE)) {
    total += plainWeight(normalized.slice(pos, match.index)) + URL_WEIGHT;
    pos = match.index + match[0].length;
  }
  return total + plainWeight(normalized.slice(pos));
}

/** @param {unknown} text @returns {boolean} */
export function isWithinLimit(text) {
  return typeof text === "string" && text.trim().length > 0 && weightedLength(text) <= MAX_WEIGHT;
}

/** Official X link that opens the compose screen pre-filled. @param {string} text @returns {string} */
export function intentUrl(text) {
  return `${INTENT_URL}?text=${encodeURIComponent(text)}`;
}

/** @returns {string} short random id for /go/<id> links */
export function newId() {
  return crypto.randomUUID().replace(/-/g, "").slice(0, 16);
}

/**
 * Discord message: one embed + [open in X][edit] row per option, then a [regenerate] row.
 * @param {string} title @param {string[]} texts @param {string[]} ids @param {string} origin
 * @returns {object}
 */
export function buildOptionsMessage(title, texts, ids, origin) {
  const many = texts.length > 1;
  const optionRows = texts.map((_, i) => ({
    type: 1,
    components: [
      { type: 2, style: 5, label: many ? `▶ 案${i + 1}をポスト画面で開く` : "▶ ポスト画面で開く", url: `${origin}/go/${ids[i]}` },
      { type: 2, style: 2, label: "✏️ 編集", custom_id: `edit:${i}` },
    ],
  }));
  return {
    content: [
      `📣 **${title}**`,
      "「▶」→ X が開いたら内容を確認して「ポストする」",
      "直したい → ✏️ 編集 ／ 全部イマイチ → 🔁 作り直す",
    ].join("\n"),
    embeds: texts.map((text, i) => ({ title: many ? `案${i + 1}` : "投稿文", description: text, color: 0x1d9bf0 })),
    components: [...optionRows, { type: 1, components: [{ type: 2, style: 1, label: "🔁 作り直す", custom_id: "regen" }] }],
    allowed_mentions: { parse: [] },
  };
}

/** @param {unknown} message @returns {string[]} option texts stored in the message embeds */
export function extractTexts(message) {
  const embeds = (message && Array.isArray(message.embeds)) ? message.embeds : [];
  return embeds.map((e) => e && e.description).filter((d) => typeof d === "string" && d.trim().length > 0);
}

/** @param {unknown} response Gemini generateContent response @returns {string[]} */
export function parseDrafts(response) {
  const text = response?.candidates?.[0]?.content?.parts?.[0]?.text;
  if (typeof text !== "string") throw new Error("Gemini の応答に文章がありません");
  const drafts = JSON.parse(text.trim().replace(FENCE_RE, ""));
  if (!Array.isArray(drafts)) throw new Error("Gemini の応答が配列ではありません");
  return drafts.filter((d) => typeof d === "string").map((d) => d.trim()).filter(Boolean);
}

/** @param {string[]} texts @returns {string} */
export function buildRegenPrompt(texts) {
  return [
    "次の X（旧Twitter）投稿案を、同じ内容のまま別の言い回しで3案書き直してください。",
    "",
    "# ルール",
    "- 日本語。1案あたり全角110文字以内",
    "- URL があれば、そのまま1回だけ末尾に残す",
    "- 元の案に無い事実・数字・URL を足さない。誇大表現・@言及・フォローやいいねのお願いは禁止",
    "- ハッシュタグは0〜2個",
    "",
    "# 元の案",
    ...texts.map((t) => `- ${t.replace(/\n/g, " ")}`),
    "",
    "# 出力",
    "3案を JSON の文字列配列だけで出力してください。",
  ].join("\n");
}

/** @param {string[]} texts @returns {string} the first URL found, or "" */
export function extractUrl(texts) {
  for (const t of texts) {
    const match = t.match(/https?:\/\/\S+/);
    if (match) return match[0];
  }
  return "";
}

/** @param {string} text @param {string} url @returns {string} */
export function ensureUrl(text, url) {
  return url && !text.includes(url) ? `${text.trim()}\n${url}` : text.trim();
}

/** @param {string[]} texts @returns {string[]} unique, postable, at most 3 */
export function uniqueValid(texts) {
  return [...new Set(texts)].filter(isWithinLimit).slice(0, MAX_OPTIONS);
}

/** Constant-time string comparison. @param {string} a @param {string} b @returns {boolean} */
export function timingSafeEqual(a, b) {
  const x = new TextEncoder().encode(a);
  const y = new TextEncoder().encode(b);
  if (x.length !== y.length) return false;
  let diff = 0;
  for (let i = 0; i < x.length; i += 1) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** @param {string} hex @returns {Uint8Array | null} */
function hexToBytes(hex) {
  if (!/^(?:[0-9a-f]{2})+$/i.test(hex)) return null;
  return new Uint8Array(hex.match(/../g).map((b) => parseInt(b, 16)));
}

/**
 * Verify Discord's Ed25519 request signature.
 * @param {string} publicKeyHex @param {string} signatureHex @param {string} timestamp @param {string} body
 * @returns {Promise<boolean>}
 */
export async function verifySignature(publicKeyHex, signatureHex, timestamp, body) {
  const key = hexToBytes(publicKeyHex || "");
  const sig = hexToBytes(signatureHex || "");
  if (!key || !sig || !timestamp) return false;
  try {
    const cryptoKey = await crypto.subtle.importKey("raw", key, { name: "Ed25519" }, false, ["verify"]);
    return await crypto.subtle.verify("Ed25519", cryptoKey, sig, new TextEncoder().encode(timestamp + body));
  } catch {
    return false;
  }
}
