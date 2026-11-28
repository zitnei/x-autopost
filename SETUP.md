# 初期設定ガイド（無料・最初に1回・約30分）

設定が終わると、**PCを切っていても**こう動きます。X のAPIキーはいりません。

```
📣 新しい作品の告知です
┌ 案1 ──────────────────┐
│ 新しく「〇〇」を公開しました！… │
└───────────────────────┘
[▶ 案1をポスト画面で開く] [✏️ 編集]
[▶ 案2をポスト画面で開く] [✏️ 編集]
[▶ 案3をポスト画面で開く] [✏️ 編集]
[🔁 作り直す]
```

| ボタン | 何が起きるか |
|---|---|
| ▶ ポスト画面で開く | 文章が入った状態で X が開く → 確認して **「ポストする」** を押す |
| ✏️ 編集 | Discord の中で文章を直せる → 直した文章で「▶」が届く |
| 🔁 作り直す | その場で AI が新しい3案を作って届ける |

届くタイミング: GitHub で新しいリポジトリを公開・Release を作ったとき / 毎日 12:00 と 20:00（変更可）

> ⚠️ キー・トークン・パスワードは、チャットや人に送らないでください。貼るのは各サービスの設定画面か、自分のターミナルだけです。

---

## 1. Discord のボットを作る（10分）

1. Discord で自分用のサーバーと、通知用のチャンネルを作る
2. **ユーザー設定 → 詳細設定 → 開発者モード** をオン
3. 通知用チャンネルを右クリック → **チャンネルIDをコピー**（メモ帳へ）
4. 自分のアイコンを右クリック → **ユーザーIDをコピー**（メモ帳へ。他人がボタンを押せないようにするため）
5. https://discord.com/developers/applications → **New Application**（名前は `xbot` など）
6. **General Information** で **APPLICATION ID** と **PUBLIC KEY** をコピー（メモ帳へ）
7. 左の **Bot** → **Reset Token** → トークンをコピー（メモ帳へ。**絶対に人に見せない**）
8. 左の **OAuth2** → **OAuth2 URL Generator**
   - SCOPES: **bot**
   - BOT PERMISSIONS: **View Channels**, **Send Messages**, **Embed Links**
   - 一番下のURLを開いて、自分のサーバーに追加

## 2. AI（Gemini）のキーを作る（3分・無料）

https://aistudio.google.com/apikey → **Create API key** → コピー（メモ帳へ）

- 無料枠では、送った内容（`profile.md` や作品の説明）が Google の改善に使われることがあります。

## 3. ボタン用のプログラム（Cloudflare Worker）を公開する（10分・無料）

1. https://dash.cloudflare.com/sign-up で無料アカウントを作る
2. PC のターミナルで `x-autopost/worker` フォルダを開いて、順番に実行:

```bash
npx wrangler login
```
（ブラウザが開くので Cloudflare で「Allow」）

```bash
npx wrangler kv namespace create TEXTS
```
表示された `id = "..."` を `wrangler.toml` の `REPLACE_WITH_KV_NAMESPACE_ID` と置き換える

3. 秘密の値を登録（1つずつ実行して、聞かれたらメモ帳の値を貼り付けて Enter）:

```bash
npx wrangler secret put DISCORD_PUBLIC_KEY
```
```bash
npx wrangler secret put DISCORD_APPLICATION_ID
```
```bash
npx wrangler secret put DISCORD_BOT_TOKEN
```
```bash
npx wrangler secret put DISCORD_CHANNEL_ID
```
```bash
npx wrangler secret put DISCORD_OWNER_ID
```
```bash
npx wrangler secret put GEMINI_API_KEY
```
```bash
npx wrangler secret put DELIVER_SECRET
```
（`DELIVER_SECRET` は自分で決める長いランダムな文字列。40文字くらいの英数字。GitHub にも同じものを登録します）

4. 公開:

```bash
npx wrangler deploy
```
最後に表示される `https://xbot-discord.〇〇.workers.dev` をメモ

5. Discord の Developer Portal に戻って **General Information → Interactions Endpoint URL** に
   `https://xbot-discord.〇〇.workers.dev/interactions` を入れて **Save Changes**（緑のメッセージが出ればOK）

## 4. GitHub に登録する（5分）

このリポジトリの **Settings → Secrets and variables → Actions**

**Secrets タブ → New repository secret**:

| Name | 中身 |
|---|---|
| `XBOT_WORKER_SECRET` | 手順3の `DELIVER_SECRET` と同じ文字列 |
| `GEMINI_API_KEY` | 手順2のキー |

**Variables タブ → New repository variable**:

| Name | 中身 |
|---|---|
| `XBOT_WORKER_URL` | `https://xbot-discord.〇〇.workers.dev` |
| `XBOT_GITHUB_USER` | `zitnei` |
| `XBOT_DAILY_TIMES` | 省略可（既定 `12:00,20:00`。止めるなら `off`） |

**Settings → Actions → General** の一番下: **Read and write permissions** → **Save**

最後に、メモ帳の値は削除してください。

## 5. 動作確認

1. **Actions → xbot-post → Run workflow**
2. 1回目は「今ある作品を記録するだけ」（昔の作品が一気に届かないように）
3. 12:00〜15:00 / 20:00〜23:00 に実行すると、定時投稿の3案がボタン付きで届きます
4. 「✏️ 編集」「🔁 作り直す」「▶」を試してみてください（▶ で開いた X は、投稿せず閉じてもOK）

## 普段の使い方

- **何もしなくていい**: 作品を公開すれば告知案が、決まった時間には日常の案が届きます
- **届いたら**: ▶ → X で確認 →「ポストする」。直したければ ✏️、全部ダメなら 🔁
- **投稿しないなら**: 放っておくだけ
- **AI を自分らしく**: `profile.md` を書き換える
- **止めたい**: リポジトリに `STOP` という空ファイルを作る（消すと再開）

## 補足

- ボタン用 Worker なしでも動きます（`DISCORD_WEBHOOK_URL` だけ登録すると、ボタンの代わりにリンクで届きます）。
- GitHub の定期実行は数分〜数十分遅れることがあります。
- このリポジトリは公開なので、届く前の投稿案は誰でも見られます。気になる場合は Settings で Private にしても動きます。
- 将来 X API で完全自動にしたくなったら、Variables に `XBOT_MODE` = `api`、Secrets に X のキー4つを入れると切り替わります（有料の可能性あり）。
