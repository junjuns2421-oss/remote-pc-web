# Remote PC Web — Chrome OS から自宅メインPCを操作 + システム音声

Chrome OS（i-FILTER環境下・VPN不可・標準ブラウザのみ）から、自宅のメインPC
（Ubuntu Linux / Windows 11 デュアルブート）を Cloudflare Tunnel 経由で
低遅延に操作し、システム音声をリアルタイムで聴くための Web システム。

```
Chrome OS / スマホ (GitHub Pages: index.html)
      │  Gist から最新のトンネルURLを取得
      ▼
Cloudflare Tunnel (https://*.trycloudflare.com)
      │  wss:// /ws (操作)  / wss:// /audio (音声)
      ▼
メインPC: server.py (FastAPI :8000) + ffmpeg (システム音声キャプチャ)
      │  起動時に cloudflared がURLを発行 → Gist の tunnel.json を更新
```

## ファイル構成

| ファイル | 役割 |
|---|---|
| `server.py` | バックエンド本体。`/ws`、`/audio`、トンネルURLの Gist 更新 |
| `requirements.txt` | Python 依存関係 |
| `.env.example` | `.env` のテンプレート（コピーして使う） |
| `.gitignore` | `.env` 等を除外 |
| `index.html` | GitHub Pages 公開用の操作・音声画面（単一ファイル） |
| `README.md` | このファイル |

## 共通の事前準備

1. **Secret Gist を作る**: https://gist.github.com で Secret Gist を作成し、
   ファイル名 `tunnel.json`、内容 `{"url": ""}` で保存。URL末尾の ID が `GIST_ID`。
2. **Fine-grained PAT を作る**: GitHub → Settings → Developer settings →
   Personal access tokens → Fine-grained tokens → **Gist の Read and write**
   権限のみ付与。有効期限は必要に応じて設定。
3. このリポジトリをメインPCに clone し、`.env` を作る:

```bash
cp .env.example .env
# .env を編集: GITHUB_TOKEN, GIST_ID を記入
# Windows の場合は AUDIO_DEVICE も記入
```

## Ubuntu でのセットアップ

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip ffmpeg pulseaudio-utils curl

# cloudflared (公式 .deb)
curl -L -o /tmp/cloudflared.deb \
  https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i /tmp/cloudflared.deb

# Python 環境
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 起動 (server.py が cloudflared も自動で立てる)
python server.py
```

- 音声は `pactl get-default-sink` の `.monitor` から取得します。
  PipeWire 環境でも `pactl` が使えれば同じ手順で動きます。
- ブラウザや動画を再生している状態で `/audio` に接続すると、その音が流れます。

### sudo 権限設定（reboot / shutdown 用）

`server.py` は Linux では `sudo -n shutdown ...` を呼びます。
パスワード入力なしで許可するため、`/etc/sudoers.d/remote-pc` を作ります
（`$USER` は自分のユーザー名に置き換え）:

```bash
echo "$USER ALL=(ALL) NOPASSWD: /sbin/shutdown" | sudo tee /etc/sudoers.d/remote-pc
sudo chmod 440 /etc/sudoers.d/remote-pc
sudo visudo -c   # 構文チェック
```

> `shutdown` のパスが違う場合は `which shutdown` で確認して書き換えてください。
> この設定を入れないと reboot / shutdown は失敗します（status は動きます）。

## Windows 11 でのセットアップ

1. **Python 3.12+** を https://www.python.org から導入（`Add python.exe to PATH` にチェック）。
2. **ffmpeg** を https://www.gyan.dev/ffmpeg/builds/ からダウンロードし、
   `bin` フォルダを PATH に追加。`ffmpeg -version` で確認。
3. **cloudflared** を https://developers.cloudflare.com/cloudflare-one/connections/connect/downloads/
   からダウンロードし、PATH の通った場所に置く。`cloudflared --version` で確認。
4. **オーディオデバイス名を確認**:

```powershell
ffmpeg -list_devices true -f dshow -i dummy
```

   出てきたオーディオデバイス名（例: `Stereo Mix (Realtek(R) Audio)`）を
   `.env` の `AUDIO_DEVICE` に記入します。Stereo Mix が無い場合は、
   VB-Audio Virtual Cable 等の仮想デバイスを入れてそれを指定してください。
   ※ Windows の shutdown / reboot は管理者権限なしでも `shutdown` コマンドで動きますが、
   ターミナルを管理者として実行すると確実です。

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python server.py
```

## GitHub Pages への公開

1. このリポジトリを GitHub に push する（`.env` は `.gitignore` 済みで push されません）。
2. リポジトリ → Settings → Pages → Source を **Deploy from a branch**、
   Branch を `main` / `/ (root)` に設定。
3. 公開 URL（`https://<user>.github.io/<repo>/`）を Chrome OS / スマホで開く。
4. 画面で Token と Gist ID を入力 → 保存 → 接続。

> Token と Gist ID は `localStorage` にのみ保存され、コードやサーバーには
> 送られません（Gist 取得時の GitHub API 呼び出しにのみ使います）。

## 使い方

- **接続**: メインPCで `server.py` が起動していることを確認してから「接続」。
  Gist の `tunnel.json` から最新の `https://*.trycloudflare.com` を取得し、
  `/ws` と `/audio` に `wss://` で接続します。
- **音量 / ミュート**: スライダーで調整。音声は 24kHz モノラル PCM を
  Web Audio API でスケジュール再生し、遅延が 0.5 秒を超えたら自動リセットします。
- **status**: OS、稼働時間、メモリ、CPU/GPU温度を表示。
- **reboot / shutdown**: 確認ダイアログのあと実行します。

## コマンドの追加方法

`server.py` の `COMMANDS` 辞書に1行追加するだけです:

```python
COMMANDS = {
    "status": get_status_text,
    "reboot": do_reboot,
    "shutdown": do_shutdown,
    # 例: LM Studio の起動
    # "lmstudio_start": lambda: subprocess.check_output(
    #     ["lm-studio", "server", "start"], text=True, timeout=30),
}
```

フロント側は `sendCmd("lmstudio_start")` を呼ぶボタンを追加してください。
`index.html` のボタン追加と `server.py` の辞書追加は対で実施します。

## 通信の安定化について

- `/ws`・`/audio` ともに 20 秒ごとに `{"type":"ping"}` を送り、
  フロントが `{"type":"pong"}` を返します。Cloudflare Tunnel の
  アイドル切断を防ぐためのハートビートです。
- 音声は無音時も ffmpeg が PCM を送り続けるため、実質的に常時通信があります。

## HTTP フォールバック（WebSocket がブロックされる環境用）

学校・会社のフィルタ（i-FILTER等）で WebSocket (`wss://`) がブロックされ、
サーバー側に `[/ws] 接続` が一切出ない場合があります。HTTP (`https://`) は
通るのに WebSocket だけ開けない、というのがその見分け方です。

その場合、フロントは自動で HTTPモードに切り替わります。

- 操作: `POST /api/cmd` (`{"cmd": "status"}` など)
- 音声: `GET /api/audio`（PCM をチャンク転送でストリーミング、同じ 24kHz / モノラル / s16le）

WebSocket が使える環境では、従来通り `/ws`・`/audio` を使います。
HTTPモードでも遅延はやや増えますが、操作と音声は使えます。

## トラブルシューティング

| 症状 | 確認すること |
|---|---|
| Gist が更新されない | `.env` の `GITHUB_TOKEN` / `GIST_ID`、PAT の Gist 権限、サーバーログの `[gist]` |
| 音声が聞こえない | Ubuntu: `pactl get-default-sink` と音が出ているか。Windows: `AUDIO_DEVICE` の綴り |
| 音声が遅れる | ブラウザのタブをアクティブにする。遅延リセット（0.5秒超）は自動で入ります |
| reboot が失敗する | Ubuntu: sudoers 設定（上記）。Windows: 管理者として実行 |
| 接続できない | メインPCで `server.py` が起動中か、Gist の URL が最新か（トンネル再起動で変わります） |
| `failed to request quick Tunnel: tls: first record...` | プロキシ環境（学校・会社のフィルタ等）で trycloudflare.com が遮断されている場合に出ます。自宅の通常回線では出ないはずです。i-FILTER環境下の Chrome OS 側ではなく、**メインPC側の回線**で確認してください |

## セキュリティの注意

- Quick Tunnel の URL は推測困難ですが公開 URL と同じ扱いです。
  **Gist は必ず Secret** にし、URL を他人と共有しないでください。
- このシステムに認証はありません。トンネル URL を知る人は誰でも
  操作・音声にアクセスできます。長期運用するなら Cloudflare Access
  や Basic 認証の追加を検討してください。
- Fine-grained PAT は Gist 権限のみに絞ってください。
