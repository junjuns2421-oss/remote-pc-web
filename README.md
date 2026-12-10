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

## 固定ドメイン (Named Tunnel) — i-FILTER許可申請用

2026-12-09 判明: Chrome OS 側で i-FILTER が `*.trycloudflare.com` を
URLブロックするため、Quick Tunnel では WebSocket も HTTP もサーバーに
届かない (server.log に接続記録なし)。CORS 問題ではない。

Quick Tunnel は再起動のたびに URL が変わるため許可申請ができない。
Named Tunnel なら URL が固定 (`https://remote.<自分のドメイン>`) になるので、
その1つだけ許可申請できる。

### 手順

1. **ドメインを用意する** (持っていない場合)
   - Cloudflare Registrar で取得するのが手間が少ない (原価販売)。
     例: `.xyz` は初年度 1〜2ドル程度、`.com` は年 10ドル前後。
     `remote` というサブドメインを使うので、ドメイン自体はなんでもよい。
   - すでに持っているドメインがあればそれを使う (サブドメインを追加するだけ)。

2. **Cloudflare アカウントを作る** (無料)
   - https://dash.cloudflare.com で `junjuns2421@gmail.com` 等で登録。
   - ドメインを Add site し、表示される Cloudflare のネームサーバー2つを、
     ドメイン取得先 (Cloudflare Registrar なら自動) で設定する。
     反映まで数分〜最大24時間。

3. **Zero Trust で Named Tunnel を作る**
   - Cloudflare ダッシュボード → Zero Trust → Networks → Tunnels
     → Create a tunnel → Cloudflared → 名前 `remote-pc`。
   - 表示されるインストールコマンドの **トークン** を控える
     (`cloudflared service install <TOKEN>` の `<TOKEN>` 部分)。
     トークンは `.env` にだけ書く。チャットや GitHub には載せない。
   - Public Hostname を追加:
     - Subdomain: `remote`
     - Domain: 自分のドメイン (例 `example.com`)
     - Service: `http://127.0.0.1:8000`
     - これで固定URLは `https://remote.example.com` になる。

4. **メインPCの `.env` に書く**

```bash
TUNNEL_HOSTNAME=remote.example.com
TUNNEL_TOKEN=<Zero Trust で表示されたトークン>
```

   `TUNNEL_HOSTNAME` が入っていると、server.py は起動時に Gist へ
   その固定URLを一度書き込み、Quick Tunnel は立てない。
   `TUNNEL_TOKEN` が空なら、代わりに `TUNNEL_NAME=remote-pc` +
   `cloudflared login` 済みの方法も使える。

5. **サーバーを更新して再起動**

```bash
cd ~/remote-pc-web
git pull
pkill -f "python server.py"
nohup ./venv/bin/python server.py > server.log 2>&1 &
grep -E "tunnel|gist" server.log | tail -20
```

   ログに `[gist] tunnel.json を更新: https://remote.example.com` と
   `[tunnel] cloudflared を起動しました (named)` が出ればOK。

6. **許可申請の前に、フィルタ外で動作確認する**
   - 自宅回線 / スマホ回線で `https://remote.example.com/` を開き、
     `{"ok":true,"os":"Linux","tunnel_url":"https://remote.example.com"}` が
     返ればトンネル自体は成功。
   - その後 GitHub Pages から接続し、status と音声を確認する。

7. **i-FILTER に許可申請する**
   - 申請するURLは固定の1つだけ: `https://remote.example.com`
     (wss も同じホストなので、別途 `wss://remote.example.com` も併記する)。
   - 申請文の例は `docs/ifilter-request.md` 参照 (別途作成)。
     承認されるまで Chrome OS からはブロックされたままになる。
     承認後も、Quick Tunnel には戻さないこと (また変わってブロックされる)。

> 注意: 固定ドメインにしても、i-FILTER の承認が下りるまでは使えない。
> 承認が難しい場合は、完全無料の Tailscale Funnel (下記) を検討すること。
> Chrome リモートデスクトップは 2026-12-09 に規制対象と確認されたため代替案にならない。

## 完全無料・固定URL (Tailscale Funnel) — 推奨

ドメイン購入なしで固定URLが取れる。無料の個人プランで
`https://<マシン名>.<tailnet>.ts.net` が固定で使え、ポート開放も不要。
Chrome リモートデスクトップが規制された環境での代替案。

1. **Tailscale アカウントを作る** (無料)
   - https://login.tailscale.com で `junjuns2421@gmail.com` 等で登録。
   - 管理コンソール → DNS → MagicDNS と HTTPS Certificates を有効化。
   - Access Controls で Funnel を有効化 (初回の `tailscale funnel` 実行時に案内が出る場合もある)。

2. **メインPC (Ubuntu) に入れる**

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
tailscale status
```

   `tailscale up` で出るURLをブラウザで開いてログインする。

3. **Funnel を起動する**

```bash
sudo tailscale funnel --bg 8000
tailscale funnel status
```

   出力例: `https://suzuki-istdei-s2a6.tail1234.ts.net/` のように固定URLが出る。
   これを控える。止めるときは `sudo tailscale funnel off`。

4. **メインPCの `.env` に書く**

```bash
TUNNEL_MODE=funnel
TUNNEL_HOSTNAME=suzuki-istdei-s2a6.tail1234.ts.net
```

   `https://` は付けない。`TUNNEL_MODE=funnel` のとき server.py は
   cloudflared を立てず、起動時に Gist へこの固定URLを書くだけ。

5. **サーバーを更新して再起動**

```bash
cd ~/remote-pc-web
git pull
pkill -f "python server.py"
nohup ./venv/bin/python server.py > server.log 2>&1 &
grep -E "tunnel|gist" server.log | tail -20
```

6. **フィルタ外で確認してから Chrome OS で試す**
   - 自宅回線 / スマホ回線で `https://<ts.netのURL>/` を開き
     `{"ok":true,...}` が返れば成功。
   - Chrome OS で同じURLを開く。i-FILTER でブロックされる場合は、
     この固定URL1つだけを許可申請する (`docs/ifilter-request.md` の
     URLを ts.net のものに置き換える)。

## 仮想ブラウザ (noVNC) — 画面を見ながらブラウザを操作する

Chrome OS からメインPCの仮想デスクトップ (XFCE) の画面を見て、
その中の Chrome をマウス・キーボードで操作する。完全無料。

仕組みは次の通り。noVNC はブラウザで動く VNC クライアントで、
`ブラウザ --WebSocket--> websockify (6080) --TCP--> TigerVNC (5902) --X--> XFCE --> Chrome`
という流れになる。

### 手順 (メインPCで1回だけ)

```bash
cd ~/remote-pc-web
git pull
bash setup-vnc.sh
```

- XFCE + TigerVNC + noVNC + Google Chrome を入れる。
  Ubuntu 24.04 の snap 版 Chromium は VNC の X サーバーにアクセスできないため、
  Google Chrome の .deb を使う。
- VNCパスワード (6〜8文字) を聞かれたら設定する。noVNC で接続するときに入力する。
- スクリプトが VNC :2 (1920x1080) と websockify (6080) を起動する。

次に Funnel の 8443番を公開する (メインの 8000番とは別ポート)。

```bash
sudo tailscale funnel --bg --https=8443 6080
tailscale funnel status
```

### 使い方 (Chrome OSから)

1. Pages で接続し、「仮想ブラウザ起動」を押す (VNC が止まっていた場合の起動用)。
2. 「Chromeを開く」を押す (仮想デスクトップ :2 で Chrome が開く)。
3. 「仮想ブラウザを開く」を押す。新しいタブで
   `https://<tailnetホスト>:8443/vnc.html` が開くので、VNCパスワードを入力する。
   例: `https://suzuki-istdei-s2a6-1.tail917e60.ts.net:8443/vnc.html`
4. 仮想デスクトップの Chrome を操作する。音は既定シンクに出るので、
   Pages の音声 (/audio) で聴けるはず。

注意:
- 8443番が i-FILTER で弾かれる場合は、同じホストの 443番に
  `--set-path` で載せる方法もあるが、noVNC の WebSocket パスが変わるため
  まずは 8443番で試すこと。
- VNCパスワードだけでは強い認証にならない。Funnel の URL は他人と共有しないこと。
- 仮想デスクトップはメインPCの実際の画面 (:1) とは別 (:2) なので、
  メインPCの画面を直接見るわけではない。

## 画面OFF・省電力で動かす (最終仕上げ)

画面を消しても PC は止まらないようにする。仮想デスクトップ :2 は
本物の画面 (:1) とは別なので、画面OFFにしても埋め込みブラウザは動く。

### 1回だけの設定 (メインPC)

```bash
cd ~/remote-pc-web
git pull
bash setup-powersave.sh
```

- GNOME: 放置してもサスペンドしない、画面ブランクは5分後、ロックはしない。
- systemd: sleep / suspend / hibernate をマスクし、フタ・電源ボタンを
  押してもサスペンドしない (`/etc/systemd/logind.conf.d/remote-pc.conf`)。

### 画面を消す方法

- 一番確実なのは **モニター本体の電源ボタン**。PCは動いたまま。
- 自動で消す場合は5分放置するとブランクになる。
- すぐ消したい場合は Chrome OS の Pages で **「画面OFF」** ボタンを押す
  (サーバーの `screen_off` コマンド)。戻すときは **「画面ON」**。
  ソフトから消せない場合はモニターの電源ボタンを使うこと。
- メインPCで直接消す場合: `bash screen-off.sh`

### 再起動後も自動で動かす (任意)

```bash
bash setup-autostart.sh
```

- `remote-pc-web.service` (user): server.py を自動起動・常駐。
- `remote-pc-vnc.service` (user): VNC :2 を自動起動。
- `remote-pc-funnel.service` (system): Tailscale Funnel を自動起動。
- 画面がなくても (ヘッドレスでも) 動く。止めるときは
  `systemctl --user stop remote-pc-web.service`。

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
