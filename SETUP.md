# 初期設定ガイド（最初に1回・約30分）

設定が終わると、**PCを切っていても**次のように自動で動きます。

| いつ | 何が起きるか | あなたの作業 |
|---|---|---|
| 1時間ごと | GitHub の新しいリリースを確認して告知 / 予約ポストを1件投稿（1日2件まで・4時間あけて） | なし |
| 毎週月曜 9時 | AI が下書きを5件作り「承認待ち」にする | スマホで見て **Merge** を押す（5分） |
| 投稿・エラー時 | Discord に通知 | 見るだけ |

> ⚠️ キー・パスワード・認証コードは、チャットや人に送らないでください。貼るのは GitHub の「Secrets」だけです。

---

## 1. X のAPIキーを作る（15分）

1. https://developer.x.com にログイン → **Free** プランで開発者登録（利用目的は「自分のアカウントの予約投稿」などでOK）
2. 自動でできるアプリ（Project / App）を開く → **User authentication settings** → **Set up**
   - App permissions: **Read and write**
   - Type of App: **Web App, Automated App or Bot**
   - Callback URI と Website URL: 自分の GitHub のURL（例 `https://github.com/zitnei`）
3. **Keys and tokens** タブで次の4つを発行してメモ帳に一時的に控える
   - API Key / API Key Secret（Consumer Keys）
   - Access Token / Access Token Secret（**手順2の後に**発行すること。先に作ったものは投稿できません）

## 2. Discord の通知先を作る（3分・任意）

1. Discord で自分だけのサーバーを作る（またはある所を使う）
2. チャンネルの ⚙ → **連携サービス** → **ウェブフック** → **新しいウェブフック** → **URLをコピー**

## 3. Gemini（AI）のキーを作る（3分・任意）

1. https://aistudio.google.com/apikey → **Create API key** → コピー
   - 無料枠では、送った内容（プロフィールや下書き）が Google の改善に使われることがあります。公開して困る内容は `profile.md` に書かないでください。

## 4. GitHub に登録する（5分）

このリポジトリのページで **Settings** を開きます。

**Secrets and variables → Actions → Secrets タブ → New repository secret** で、次を1つずつ登録:

| Name | 中身 |
|---|---|
| `X_API_KEY` | API Key |
| `X_API_SECRET` | API Key Secret |
| `X_ACCESS_TOKEN` | Access Token |
| `X_ACCESS_SECRET` | Access Token Secret |
| `DISCORD_WEBHOOK_URL` | 手順2のURL（任意） |
| `GEMINI_API_KEY` | 手順3のキー（任意） |

同じ画面の **Variables タブ → New repository variable**:

| Name | 中身 |
|---|---|
| `XBOT_GITHUB_USER` | `zitnei`（リリースを告知したい GitHub ユーザー名） |
| `XBOT_MAX_POSTS_PER_DAY` | 省略可（既定 2）。慣れたら 3〜5 に |
| `XBOT_MIN_INTERVAL_MINUTES` | 省略可（既定 240） |

**Actions → General** の一番下:
- Workflow permissions: **Read and write permissions**
- ✅ **Allow GitHub Actions to create and approve pull requests**
- **Save**

登録が終わったら、メモ帳に控えたキーは削除してください。

## 5. 動作確認（3分）

1. **Actions** タブ → **xbot-weekly-drafts** → **Run workflow** → しばらくすると **Pull requests** に下書きが届く
2. 内容を確認して **Merge pull request**
3. **Actions** → **xbot-post** → **Run workflow** → 7時〜23時なら1件投稿され、Discord に通知が来ます

## 普段の使い方

- **毎週月曜**: Discord に「下書きができました」が来たら、スマホの GitHub アプリで開いて Merge するだけ
- **自分で書きたいとき**: `queue.json` に追記（GitHub の画面から直接編集できます）
- **止めたいとき**: リポジトリに `STOP` という名前の空ファイルを作る（消すと再開）
- **リリース告知**: いつも通り GitHub で Release を作るだけ

## 注意

- GitHub は、60日間リポジトリに動きがないと定期実行を自動で止めることがあります。止まったら Actions 画面のボタンで再開できます。
- このリポジトリは公開されているので、`queue.json` や下書きは投稿前でも誰でも見られます。キー類は Secrets に入っているので見られません。
