"""
メインPC側バックエンド: FastAPI + Uvicorn + WebSockets
- /ws    : 遠隔操作・ステータス取得 (テキストJSON)
- /audio : システム音声ストリーミング (24kHz / mono / s16le, 4800バイト ≒ 0.1秒単位)
- Quick Tunnel モード: 起動時に cloudflared Quick Tunnel を立て、発行URLを Secret Gist の tunnel.json に書き込む
- Named Tunnel モード: TUNNEL_HOSTNAME / TUNNEL_TOKEN を .env に設定すると固定ドメインで起動し、Gist にはその固定URLを書き込む
  (i-FILTER で trycloudflare.com がブロックされる環境用。固定URLなら許可申請ができる)

Ubuntu / Windows 11 両対応 (platform.system() で判別)
使い方: python server.py  (PORT は .env で変更可)
"""
import asyncio
import base64
import hashlib
from contextlib import asynccontextmanager
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from datetime import timedelta

import httpx
import psutil
from dotenv import load_dotenv
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

load_dotenv()

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GIST_ID = os.getenv("GIST_ID", "")
# Windows 用: ffmpeg の DirectShow オーディオデバイス名
# 例: "Stereo Mix (Realtek(R) Audio)" / "virtual-audio-capturer" など
# 確認方法: ffmpeg -list_devices true -f dshow -i dummy
AUDIO_DEVICE = os.getenv("AUDIO_DEVICE", "")
PORT = int(os.getenv("PORT", "8000"))
HOST = os.getenv("HOST", "127.0.0.1")
# 固定ドメイン (Named Tunnel) 用。未設定なら Quick Tunnel モード。
# TUNNEL_HOSTNAME: 例 remote.example.com (Cloudflare Zero Trust で設定した Public Hostname)
# TUNNEL_TOKEN: Zero Trust ダッシュボードでトンネル作成時に表示されるトークン
# TUNNEL_NAME: トークンを使わない場合のトンネル名 (cloudflared login 済みのときのみ)
TUNNEL_HOSTNAME = os.getenv("TUNNEL_HOSTNAME", "").strip()
TUNNEL_TOKEN = os.getenv("TUNNEL_TOKEN", "").strip()
TUNNEL_NAME = os.getenv("TUNNEL_NAME", "").strip()
# TUNNEL_MODE: ""=自動 (TOKEN/NAMEがあれば named、なければ quick)
# "funnel"=Tailscale Funnel (別途 `tailscale funnel --bg 8000` で公開し、cloudflaredは立てない。完全無料・固定URL用)
TUNNEL_MODE = os.getenv("TUNNEL_MODE", "").strip().lower()
# 埋め込み仮想ブラウザの画面 (TigerVNC :2、1920x1080)
# :1 はメインPCの実際のデスクトップが使っていることがあるため、VNCは :2 を使う。
SCREEN_DISPLAY = os.getenv("SCREEN_DISPLAY", ":2")
SCREEN_WIDTH = int(os.getenv("SCREEN_WIDTH", "1920"))
SCREEN_HEIGHT = int(os.getenv("SCREEN_HEIGHT", "1080"))

# api.trycloudflare.com (APIエンドポイント) を誤って拾わないよう除外する。
# 発行されるURLは https://<ランダム>.trycloudflare.com の形。
TUNNEL_RE = re.compile(r"https://(?!api\.)[a-zA-Z0-9\-]+\.trycloudflare\.com")
CHUNK_BYTES = 4800  # 24000Hz * 2byte * 0.1s
HEARTBEAT_SEC = 20

_current_tunnel_url: str | None = None


# ---------------------------------------------------------------------------
# Gist へのトンネルURL書き込み
# ---------------------------------------------------------------------------
async def update_gist(url: str) -> bool:
    """Secret Gist 内の tunnel.json を {"url": "..."} で更新する。"""
    global _current_tunnel_url
    if url == _current_tunnel_url:
        return True
    if not GITHUB_TOKEN or not GIST_ID:
        print("[gist] GITHUB_TOKEN / GIST_ID が未設定のため更新をスキップ", flush=True)
        return False
    payload = {
        "files": {
            "tunnel.json": {"content": json.dumps({"url": url}, ensure_ascii=False)}
        }
    }
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.patch(
                f"https://api.github.com/gists/{GIST_ID}",
                headers=headers, json=payload,
            )
            r.raise_for_status()
        _current_tunnel_url = url
        print(f"[gist] tunnel.json を更新: {url}", flush=True)
        return True
    except Exception as e:
        print(f"[gist] 更新失敗: {e}", flush=True)
        return False


async def run_cloudflared_loop():
    """cloudflared を起動する。
    - Named Tunnel (TUNNEL_TOKEN または TUNNEL_NAME 設定時): 固定ドメインで起動。
      Gist には起動時に一度だけ固定URL (https://TUNNEL_HOSTNAME) を書き込む。
    - Quick Tunnel (未設定時): 従来通り --url で立て、stderr からURLを抽出して Gist に書く。
    すぐ終了した場合は 30 秒待ってから再起動する (失敗時の連打防止)。"""
    # Named Tunnel: 固定URLを Gist に一度書き込む (URLが変わらないので毎回不要)
    if TUNNEL_HOSTNAME:
        await update_gist(f"https://{TUNNEL_HOSTNAME}")
    while True:
        started = time.monotonic()
        if TUNNEL_TOKEN:
            args = ["cloudflared", "tunnel", "--no-autoupdate", "run", "--token", TUNNEL_TOKEN]
        elif TUNNEL_NAME:
            args = ["cloudflared", "tunnel", "--no-autoupdate", "run", TUNNEL_NAME]
        else:
            args = ["cloudflared", "tunnel", "--url", f"http://{HOST}:{PORT}"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            print("[tunnel] cloudflared が見つかりません。PATHを確認してください。", flush=True)
            await asyncio.sleep(30)
            continue

        print(f"[tunnel] cloudflared を起動しました ({'named' if (TUNNEL_TOKEN or TUNNEL_NAME) else 'quick'})", flush=True)
        # stderr を行単位で読む (Quick Tunnel のURLはここに出る)
        assert proc.stderr is not None
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            text = line.decode(errors="ignore").rstrip()
            if text:
                print(f"[cloudflared] {text}", flush=True)
            if not (TUNNEL_TOKEN or TUNNEL_NAME):
                m = TUNNEL_RE.search(text)
                if m:
                    await update_gist(m.group(0))

        await proc.wait()
        lived = time.monotonic() - started
        wait = 30 if lived < 10 else 5
        print(f"[tunnel] cloudflared が終了しました({lived:.1f}秒稼働)。{wait}秒後に再起動します", flush=True)
        await asyncio.sleep(wait)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if TUNNEL_MODE == "funnel":
        # Tailscale Funnel: cloudflaredは立てない。固定URLをGistに書くだけ。
        # 公開は別途 `sudo tailscale funnel --bg 8000` で行う。
        if TUNNEL_HOSTNAME:
            await update_gist(f"https://{TUNNEL_HOSTNAME}")
        else:
            print("[tunnel] funnelモードですが TUNNEL_HOSTNAME が未設定です", flush=True)
        yield
        return
    task = asyncio.create_task(run_cloudflared_loop())
    yield
    task.cancel()


app = FastAPI(title="remote-pc-web", lifespan=lifespan)
# GitHub Pages (別オリジン) からの fetch (POST /api/cmd, GET /api/audio) に必須。
# WebSocket には不要だが、HTTP フォールバックでは CORS が無いと
# ブラウザが "Failed to fetch" でブロックする。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


@app.get("/")
async def health():
    return JSONResponse({
        "ok": True, "os": platform.system(),
        "tunnel_url": _current_tunnel_url,
    })


# ---------------------------------------------------------------------------
# システム情報 / コマンド定義
# ---------------------------------------------------------------------------
def _fmt_uptime() -> str:
    sec = int(time.time() - psutil.boot_time())
    return str(timedelta(seconds=sec))


def _temperatures() -> str:
    lines: list[str] = []
    try:
        temps = psutil.sensors_temperatures()  # Linux のみ有効なことが多い
        for name, entries in temps.items():
            for e in entries:
                lines.append(f"{name}/{e.label or '':>s}: {e.current:.1f}°C")
    except Exception:
        pass
    if not lines:
        # NVIDIA GPU があれば nvidia-smi で取得
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=temperature.gpu",
                 "--format=csv,noheader"],
                text=True, timeout=5,
            ).strip()
            if out:
                lines.append(f"GPU: {out}°C")
        except Exception:
            pass
    return "\n".join(lines) if lines else "温度情報なし (センサー未対応)"


def get_status_text() -> str:
    mem = psutil.virtual_memory()
    cpu = psutil.cpu_percent(interval=None)
    return (
        f"OS: {platform.system()} {platform.release()} ({platform.machine()})\n"
        f"稼働時間: {_fmt_uptime()}\n"
        f"CPU使用率: {cpu:.1f}%  /  CPU数: {psutil.cpu_count()}\n"
        f"メモリ: {mem.used // 1024 // 1024}MB / {mem.total // 1024 // 1024}MB "
        f"({mem.percent:.1f}%)\n"
        f"温度:\n{_temperatures()}"
    )


def _run_detached(cmd: list[str]) -> str:
    """再起動/シャットダウンは返信後に実行するため、1秒遅延で別スレッドから呼ぶ。"""
    def _do():
        time.sleep(1)
        try:
            subprocess.Popen(cmd)
        except Exception as e:
            print(f"[cmd] 実行失敗 {cmd}: {e}", flush=True)
    threading.Thread(target=_do, daemon=True).start()
    return f"実行します: {' '.join(cmd)}"


def do_reboot() -> str:
    if platform.system() == "Windows":
        return _run_detached(["shutdown", "/r", "/t", "0"])
    # Linux: sudo NOPASSWD 設定が必要 (README参照)。sudoなしで動く環境なら sudo を外す。
    return _run_detached(["sudo", "-n", "shutdown", "-r", "now"])


def do_shutdown() -> str:
    if platform.system() == "Windows":
        return _run_detached(["shutdown", "/s", "/t", "0"])
    return _run_detached(["sudo", "-n", "shutdown", "-h", "now"])


# --- 仮想ブラウザ (noVNC / TigerVNC :2) ---
# setup-vnc.sh で XFCE + TigerVNC + noVNC + Chrome を入れたあと使う。
# VNC自体は ~/start-vnc.sh が起動する。ここからは Pages のボタンで起動/停止できる。
def _vnc_running() -> tuple[bool, bool]:
    def _pgrep(pat: str) -> bool:
        try:
            return subprocess.run(["pgrep", "-f", pat], capture_output=True, timeout=5).returncode == 0
        except Exception:
            return False
    return (_pgrep(r"Xtigervnc :2") or _pgrep(r"Xvnc :2")), _pgrep(r"websockify.*6080")


def do_vnc_status() -> str:
    vnc, wsock = _vnc_running()
    return f"VNC :2 (5902): {'起動中' if vnc else '停止中'}\nwebsockify (6080): {'起動中' if wsock else '停止中'}"


def do_vnc_start() -> str:
    if platform.system() == "Windows":
        return "VNC は Ubuntu 用です。Windows では使えません。"
    home = os.path.expanduser("~")
    script = os.path.join(home, "start-vnc.sh")
    if not os.path.exists(script):
        return "start-vnc.sh がありません。先に bash setup-vnc.sh を実行してください。"
    out = subprocess.run(["bash", script], capture_output=True, text=True, timeout=30)
    subprocess.run(["pkill", "-f", "vncconfig"], capture_output=True, timeout=5)
    return (out.stdout + out.stderr).strip() or "VNC を起動しました"


def do_vnc_stop() -> str:
    if platform.system() == "Windows":
        return "VNC は Ubuntu 用です。Windows では使えません。"
    home = os.path.expanduser("~")
    script = os.path.join(home, "stop-vnc.sh")
    if os.path.exists(script):
        out = subprocess.run(["bash", script], capture_output=True, text=True, timeout=30)
        return (out.stdout + out.stderr).strip() or "VNC を止めました"
    subprocess.run(["vncserver", "-kill", ":2"], capture_output=True, timeout=10)
    subprocess.run(["pkill", "-f", "websockify.*6080"], capture_output=True, timeout=10)
    return "VNC を止めました"


def do_chrome_close() -> str:
    """仮想ブラウザ用プロファイルの Chrome だけ閉じる (キオスク解除用)。
    キオスクは F11 やマウスを上に持って行っても抜けられないため、
    Pages のボタン1つで確実に閉じられる逃げ道として使う。
    本物のデスクトップの Chrome は別プロファイルなので閉じない。"""
    if platform.system() == "Windows":
        return "仮想ブラウザは Ubuntu 用です。Windows では使えません。"
    subprocess.run(["pkill", "-f", "chrome-profile-vnc"], capture_output=True, timeout=5)
    time.sleep(0.5)
    running = subprocess.run(["pgrep", "-f", "chrome-profile-vnc"],
                             capture_output=True, timeout=5).returncode == 0
    return "Chrome を閉じました。デスクトップに戻ります。" if not running else "Chrome がまだ動いています。もう一度押してください。"


def do_chrome_start() -> str:
    """仮想デスクトップ :2 で Chrome を開く。音は既定シンクに出るので /audio で聴ける。"""
    if platform.system() == "Windows":
        return "仮想ブラウザは Ubuntu 用です。Windows では使えません。"
    vnc, _ = _vnc_running()
    if not vnc:
        return "VNC :2 が動いていません。先に vnc_start を実行してください。"
    home = os.path.expanduser("~")
    try:
        subprocess.Popen(
            ["/usr/bin/google-chrome-stable", "--no-sandbox", "--disable-gpu",
             "--ozone-platform=x11", "--window-size=1920,1080", "--window-position=0,0",
             f"--user-data-dir={home}/.chrome-profile-vnc"],
            env=_screen_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "google-chrome-stable が見つかりません。bash setup-vnc.sh を実行してください。"
    return "仮想デスクトップ :2 で Chrome を開きました。"


# --- 埋め込み仮想ブラウザ (スクリーンショット + xdotool) ---
# noVNC の別URLを開かず、今の /ws だけで画面を送る。i-FILTER の URL ブロックを受けない。
# 高速化の要点:
#  - 画面取得はバックグラウンドスレッドで常時まわし、最新フレームをキャッシュする。
#    /ws の要求はキャッシュを即返すだけなので、マウス/キー操作が取得待ちで詰まらない。
#  - スクショは base64 JSON ではなくバイナリ (JPEGそのまま) で送る。33%軽い。
#  - xdotool / status はイベントループを塞がないよう to_thread で実行する。
#  - 通信は従来通り同じホスト:443 の /ws だけ。新規ポート・新規ドメインは使わない
#    (i-FILTER に新たに規制される要素を作らない)。
def _screen_env() -> dict:
    home = os.path.expanduser("~")
    env = dict(os.environ, DISPLAY=SCREEN_DISPLAY,
               XAUTHORITY=os.path.join(home, ".Xauthority"),
               XDG_SESSION_TYPE="x11", GDK_BACKEND="x11")
    # Wayland が残っていると Chrome が --ozone-platform=x11 でも
    # 本物のデスクトップ (Wayland :1) に出てしまうので消す。
    env.pop("WAYLAND_DISPLAY", None)
    return env


_screen_lock = threading.Lock()
_screen_cache: dict = {"data": None, "ts": 0.0, "error": "", "capture_ms": 0}
_screen_thread_started = False
_screen_clients = 0


_mss = None
_mss_failed = False
_mss_ctx = None  # (sct, monitor) を使い回す。毎回 mss() を作ると1枚ごとに X へ接続し直す。
_mss_lock = threading.Lock()  # mss の接続はスレッドセーフではないので直列化する

# 最後に受け取ったマウス位置 (1920x1080座標)。Xのカーソルはフレームバッファに
# 入らないため、mss/importのキャプチャには写らない。マウスだけ動かしても
# 絵が変わらず、重複判定で捨てられてfpsが1のままになる原因だった。
# そのためキャプチャ時にここへカーソルを描き込む。動かせば絵が変わる。
_mouse_pos = [960, 540]

def _capture_mss() -> tuple[bytes | None, str, float]:
    """mss + Pillow で画面を取る。X への接続 (mss インスタンス) を使い回す。
    毎回作り直すと1枚ごとに接続し直しになり、FHDではそれだけで重くなる。
    失敗したら二度と試さない (フォールバックへ)。"""
    global _mss, _mss_failed, _mss_ctx
    if _mss_failed:
        return None, "mss不可", 0
    started = time.monotonic()
    with _mss_lock:
        try:
            if _mss is None:
                import mss as _mss_mod
                from PIL import Image as _Image
                _mss = (_mss_mod, _Image)
            mss_mod, Image = _mss
            if _mss_ctx is None:
                # mss はプロセスの DISPLAY を見るので :2 にする
                old_display = os.environ.get("DISPLAY")
                os.environ["DISPLAY"] = SCREEN_DISPLAY
                try:
                    sct = mss_mod.mss()
                    _mss_ctx = (sct, sct.monitors[1])
                finally:
                    if old_display is None:
                        os.environ.pop("DISPLAY", None)
                    else:
                        os.environ["DISPLAY"] = old_display
            sct, mon = _mss_ctx
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            # 高fps要求時は解像度を下げて取得を速くする (1920x1080のJPEGは1280x720より重いため60fpsは無理)
            _hi = _screen_cache.get("hi_fps", False)
            _light = _screen_cache.get("light", False)
            _tw, _th = (640, 360) if _light else ((960, 540) if _hi else (SCREEN_WIDTH, SCREEN_HEIGHT))
            if img.size != (_tw, _th):
                img = img.resize((_tw, _th))
            # リモートカーソルを描き込む (Xカーソルはキャプチャに写らないため)
            try:
                from PIL import ImageDraw as _Draw
                _d = _Draw.Draw(img)
                _cx = _mouse_pos[0] * _tw / SCREEN_WIDTH
                _cy = _mouse_pos[1] * _th / SCREEN_HEIGHT
                _s = max(6, _tw // 90)  # カーソルサイズ (軽量時も見える大きさ)
                _pts = [(_cx, _cy), (_cx, _cy + _s * 1.6), (_cx + _s * 0.45, _cy + _s * 1.15),
                        (_cx + _s * 0.7, _cy + _s * 1.7), (_cx + _s * 0.9, _cy + _s * 1.55),
                        (_cx + _s * 0.65, _cy + _s), (_cx + _s * 1.1, _cy + _s)]
                _d.polygon(_pts, fill=(255, 255, 255), outline=(0, 0, 0))
            except Exception:
                pass
            import io as _io
            buf = _io.BytesIO()
            img.save(buf, "JPEG", quality=30 if _screen_cache.get("light", False) else 40, subsampling=2)
            return buf.getvalue(), "", (time.monotonic() - started) * 1000
        except Exception as e:
            try:
                if _mss_ctx is not None:
                    _mss_ctx[0].close()
            except Exception:
                pass
            _mss_ctx = None
            _mss_failed = True
            return None, f"mss失敗: {e}", (time.monotonic() - started) * 1000


def _capture_once() -> tuple[bytes | None, str, float]:
    """1枚だけ画面を JPEG バイトで取る。(data, error, capture_ms)"""
    if platform.system() == "Windows":
        return None, "画面キャプチャは Ubuntu 用です", 0
    # mss が使えればそれが最速。ダメなら従来の import / ffmpeg へ。
    data, err, ms = _capture_mss()
    if data:
        return data, "", ms
    started = time.monotonic()
    # ImageMagick の import (軽い・速い)
    try:
        out = subprocess.run(
            ["import", "-window", "root", "-display", SCREEN_DISPLAY,
             "-quality", "55", "jpg:-"],
            capture_output=True, timeout=8,
        )
        if out.returncode == 0 and out.stdout:
            return out.stdout, "", (time.monotonic() - started) * 1000
    except FileNotFoundError:
        pass
    except Exception as e:
        err_import = str(e)
    else:
        err_import = out.stderr.decode(errors="ignore")[:200] if out.stderr else "import が失敗しました"
    # フォールバック: ffmpeg x11grab
    try:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error",
             "-f", "x11grab", "-video_size", f"{SCREEN_WIDTH}x{SCREEN_HEIGHT}",
             "-i", SCREEN_DISPLAY, "-frames:v", "1", "-q:v", "5",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
            capture_output=True, timeout=8,
        )
        if out.returncode == 0 and out.stdout:
            return out.stdout, "", (time.monotonic() - started) * 1000
    except Exception as e:
        return None, f"画面が取れませんでした (import: {err_import} / ffmpeg: {e})。VNC :2 が動いているか確認してください (vnc_start)。", (time.monotonic() - started) * 1000
    return None, f"画面が取れませんでした (import: {err_import})。VNC :2 が動いているか確認してください (vnc_start)。", (time.monotonic() - started) * 1000


def _screen_worker():
    """クライアントが画面を見ている間だけキャプチャして最新フレームを保持する。
    誰も見ていないときは取得を止めて省電力にする (従来は常時回っていた)。"""
    while True:
        if _screen_clients <= 0:
            time.sleep(1)
            continue
        data, err, ms = _capture_once()
        with _screen_lock:
            if data:
                _screen_cache["data"] = data
                _screen_cache["ts"] = time.time()
                _screen_cache["error"] = ""
                _screen_cache["capture_ms"] = ms
            else:
                _screen_cache["error"] = err
                _screen_cache["capture_ms"] = ms
        # 取得が速ければすぐ次へ、遅ければ少し休む。CPUに余裕がある前提で待たない。
        time.sleep(0.005)


def ensure_screen_worker():
    global _screen_thread_started
    if _screen_thread_started:
        return
    _screen_thread_started = True
    threading.Thread(target=_screen_worker, daemon=True).start()


def capture_screen() -> tuple[str | None, str]:
    """互換用: キャッシュから base64 を返す。"""
    ensure_screen_worker()
    with _screen_lock:
        data, ts, err = _screen_cache["data"], _screen_cache["ts"], _screen_cache["error"]
    if data and time.time() - ts < 5:
        return base64.b64encode(data).decode(), ""
    if err:
        return None, err
    return None, "画面を取得中です。VNC :2 が動いているか確認してください (vnc_start)。"
    return None, "画面が取れませんでした"


_input_lock = threading.Lock()

def _xdotool(*args: str) -> str:
    try:
        out = subprocess.run(["xdotool", *args], capture_output=True, text=True,
                             timeout=2, env=_screen_env())
        if out.returncode != 0:
            return f"xdotool 失敗: {(out.stderr or '').strip()}"
        return ""
    except FileNotFoundError:
        return "xdotool がありません。sudo apt install -y xdotool を実行してください。"
    except Exception as e:
        return f"xdotool エラー: {e}"


def do_paste_text(text: str) -> str:
    """日本語入力用: テキストを :2 のクリップボードに入れて Ctrl+V で貼り付ける。
    xdotool type は日本語のキーシムがなく打てないため、クリップボード経由が確実。"""
    if platform.system() == "Windows":
        return "貼り付けは Ubuntu 用です"
    text = (text or "")
    if not text:
        return "貼り付ける文字がありません"
    env = _screen_env()
    # xclip がなければ xsel を使う。どちらもなければ案内する。
    clip = None
    for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        try:
            r = subprocess.run(cmd, input=text.encode(), capture_output=True, timeout=5, env=env)
            if r.returncode == 0:
                clip = cmd[0]
                break
        except FileNotFoundError:
            continue
        except Exception:
            continue
    if not clip:
        return "xclip / xsel がありません。sudo apt install -y xclip を実行してください。"
    e = _xdotool("key", "ctrl+v")
    if e:
        return f"クリップボードに入れました ({clip}) が、貼り付けに失敗: {e}"
    return f"貼り付けました ({len(text)}文字)"


def do_browser_open_url(url: str) -> str:
    """仮想デスクトップで Chrome に URL を開く。"""
    if platform.system() == "Windows":
        return "仮想ブラウザは Ubuntu 用です"
    url = (url or "").strip()
    if not url:
        return do_chrome_start()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    vnc, _ = _vnc_running()
    if not vnc:
        return "VNC :2 が動いていません。先に vnc_start を実行してください。"
    home = os.path.expanduser("~")
    try:
        subprocess.Popen(
            ["/usr/bin/google-chrome-stable", "--no-sandbox", "--disable-gpu",
             "--ozone-platform=x11", "--window-size=1920,1080", "--window-position=0,0",
             f"--user-data-dir={home}/.chrome-profile-vnc", url],
            env=_screen_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "google-chrome-stable が見つかりません。bash setup-vnc.sh を実行してください。"
    return f"Chrome で開きました: {url}"


def do_screen_off() -> str:
    """本物の画面 (:1) を消す。モニターの電源ボタンが一番確実だが、ソフトからも試みる。"""
    if platform.system() == "Windows":
        return "画面OFFは Ubuntu 用です"
    home = os.path.expanduser("~")
    env = dict(os.environ, DISPLAY=":1",
               XAUTHORITY=os.path.join(home, ".Xauthority"))
    # X の場合
    r = subprocess.run(["xset", "dpms", "force", "off"], capture_output=True, text=True, timeout=5, env=env)
    if r.returncode == 0:
        return "画面をOFFにしました (DPMS)。戻すには screen_on か、モニターの電源ボタン / マウス・キー操作です。"
    # Wayland (GNOME) の場合
    r = subprocess.run(
        ["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.DisplayConfig",
         "--object-path", "/org/gnome/Mutter/DisplayConfig",
         "--method", "org.gnome.Mutter.DisplayConfig.SetPowerSaveMode", "1"],
        capture_output=True, text=True, timeout=5, env=env)
    if r.returncode == 0:
        return "画面をOFFにしました (Wayland PowerSave)。戻すには screen_on です。"
    return "ソフトから画面を消せませんでした。モニター本体の電源ボタンを使ってください。"


def do_display_fix() -> str:
    """画面が真っ黒のときの復旧: 省電力設定を元に戻し、GDMを再起動して画面をつける。
    裏でサーバーが動いているときに、Chrome OS から1ボタンで実行するためのもの。"""
    if platform.system() == "Windows":
        return "画面復旧は Ubuntu 用です"
    import shutil
    msgs: list[str] = []
    # 1. logind の設定を外す (フタ・電源ボタンでサスペンドしない設定を解除)
    r = subprocess.run(["sudo", "-n", "rm", "-f", "/etc/systemd/logind.conf.d/remote-pc.conf"],
                       capture_output=True, timeout=10)
    msgs.append("logind設定を削除" if r.returncode == 0 else "logind削除にはsudoパスワードが必要です。埋め込み端末で手動実行してください。")
    # 2. sleep/suspend のマスクを解除
    r = subprocess.run(["sudo", "-n", "systemctl", "unmask", "sleep.target", "suspend.target",
                    "hibernate.target", "hybrid-sleep.target"],
                   capture_output=True, timeout=10)
    msgs.append("sleepマスクを解除" if r.returncode == 0 else "unmaskにはsudoパスワードが必要です。埋め込み端末で手動実行してください。")
    # 3. GNOME の電源設定をリセット
    for args in [
        ["gsettings", "reset", "org.gnome.settings-daemon.plugins.power", "sleep-inactive-ac-type"],
        ["gsettings", "reset", "org.gnome.settings-daemon.plugins.power", "sleep-inactive-battery-type"],
        ["gsettings", "reset", "org.gnome.desktop.session", "idle-delay"],
        ["gsettings", "reset", "org.gnome.desktop.screensaver", "lock-enabled"],
        ["gsettings", "reset", "org.gnome.desktop.screensaver", "idle-activation-enabled"],
    ]:
        try:
            subprocess.run(args, capture_output=True, timeout=5)
        except Exception:
            pass
    msgs.append("GNOME電源設定をリセット")
    # 4. 画面をつける
    try:
        subprocess.run(["xset", "dpms", "force", "on"], capture_output=True, timeout=5,
                       env=dict(os.environ, DISPLAY=":1"))
    except Exception:
        pass
    # 5. GDM と logind を再起動 (画面が戻るはず。10秒ほど待つこと)
    r1 = subprocess.run(["sudo", "-n", "systemctl", "restart", "systemd-logind"],
                   capture_output=True, timeout=15)
    r2 = subprocess.run(["sudo", "-n", "systemctl", "restart", "gdm"],
                   capture_output=True, timeout=15)
    if r1.returncode == 0 and r2.returncode == 0:
        msgs.append("GDMを再起動しました。10秒ほど待って画面を確認してください。")
    else:
        msgs.append("GDM再起動にはsudoパスワードが必要です。埋め込み端末で sudo systemctl restart gdm を実行してください。")
    return "\n".join(msgs)


def _gnome_env() -> dict:
    """GNOME セッション (gdm / gnome-shell) の環境変数を /proc から拾う。
    サーバー自身の DBUS_SESSION_BUS_ADDRESS では GDM の Mutter に届かないため。"""
    home = os.path.expanduser("~")
    base = dict(os.environ, DISPLAY=":1",
                XAUTHORITY=os.path.join(home, ".Xauthority"))
    for name in ("gdm", "gnome-shell"):
        try:
            out = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True, timeout=5)
            for pid in out.stdout.split():
                try:
                    raw = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
                    env = dict(base)
                    for item in raw:
                        if b"=" in item:
                            k, v = item.decode(errors="ignore").split("=", 1)
                            if k in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE"):
                                env[k] = v
                    if "DBUS_SESSION_BUS_ADDRESS" in env:
                        return env
                except Exception:
                    continue
        except Exception:
            continue
    return base


def do_screen_on() -> str:
    """本物の画面 (:1) をつける。成功したかどうかを結果で返す (以前は常に成功表示だったバグを修正)。"""
    if platform.system() == "Windows":
        return "画面ONは Ubuntu 用です"
    env = _gnome_env()
    out: list[str] = []
    r = subprocess.run(["xset", "dpms", "force", "on"], capture_output=True, text=True, timeout=5, env=env)
    out.append(f"xset dpms on: rc={r.returncode} {r.stderr.strip()[:200]}".strip())
    r = subprocess.run(
        ["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.DisplayConfig",
         "--object-path", "/org/gnome/Mutter/DisplayConfig",
         "--method", "org.gnome.Mutter.DisplayConfig.SetPowerSaveMode", "0"],
        capture_output=True, text=True, timeout=5, env=env)
    out.append(f"gdbus PowerSaveMode 0: rc={r.returncode} {r.stdout.strip()[:100]} {r.stderr.strip()[:200]}".strip())
    # ロック解除も試す (画面がロック画面のままの場合)
    r = subprocess.run(["loginctl", "unlock-sessions"], capture_output=True, text=True, timeout=5)
    out.append(f"loginctl unlock: rc={r.returncode}")
    ok = "rc=0" in out[0] or "rc=0" in out[1]
    return ("画面ONを試しました (成功した方法があるか確認してください):\n" if ok else "画面ONは失敗しました。GDM再起動が必要です:\n") + "\n".join(out)


def do_screen_diag() -> str:
    """画面キャプチャの実測を返す。fpsが1になる原因の切り分け用。"""
    import time as _time
    with _screen_lock:
        data, ts, err, ms = _screen_cache["data"], _screen_cache["ts"], _screen_cache["error"], _screen_cache["capture_ms"]
    age = _time.time() - ts if ts else -1
    send_ms = _screen_cache.get("send_ms", 0)
    dup = _screen_cache.get("dup_skipped", 0)
    sent = _screen_cache.get("sent_frames", 0)
    lines = [f"clients={_screen_clients} cache_age={age:.2f}s last_capture_ms={ms:.0f} last_send_ms={send_ms:.0f} sent={sent} dup_skipped={dup} error={err or '-'}"]
    # 3回だけ実測して、取得そのものが遅いか測る
    for i in range(3):
        d, e, m = _capture_once()
        lines.append(f"capture#{i+1}: {'ok' if d else 'NG'} {m:.0f}ms {len(d) if d else 0}B {e[:80] if e else ''}")
    # FHDで import (ImageMagick) が mss より速いか測る。速い方を今後の取得方法に使う。
    for i in range(2):
        _t0 = _time.monotonic()
        try:
            out = subprocess.run(
                ["import", "-window", "root", "-display", SCREEN_DISPLAY,
                 "-quality", "40", "jpg:-"],
                capture_output=True, timeout=8,
            )
            lines.append(f"import#{i+1}: {'ok' if out.returncode == 0 and out.stdout else 'NG'} {(_time.monotonic() - _t0) * 1000:.0f}ms {len(out.stdout)}B")
        except Exception as e:
            lines.append(f"import#{i+1}: NG {str(e)[:80]}")
    return "\n".join(lines)


def do_display_diag() -> str:
    """画面が真っ黒の原因を調べる。GDM / セッション / ディスプレイの状態を返す。"""
    if platform.system() == "Windows":
        return "Ubuntu 用です"
    out: list[str] = []
    for cmd in [
        ["systemctl", "is-active", "gdm"],
        ["systemctl", "is-active", "systemd-logind"],
        ["loginctl", "list-sessions"],
        ["ls", "/tmp/.X11-unix/"],
    ]:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        out.append(f"$ {' '.join(cmd)} -> rc={r.returncode}\n{(r.stdout or r.stderr).strip()[:500]}")
    r = subprocess.run(["ps", "aux"], capture_output=True, text=True, timeout=5)
    lines = [ln for ln in r.stdout.splitlines() if any(k in ln for k in ("gdm", "gnome-shell", "Xorg", "Xwayland", "mutter")) and "grep" not in ln]
    out.append("プロセス:\n" + ("\n".join(lines[:10]) if lines else "(gdm/gnome-shell/Xorg なし)"))
    r = subprocess.run(["systemctl", "status", "gdm", "--no-pager"], capture_output=True, text=True, timeout=5)
    out.append("gdm status:\n" + r.stdout[:800])
    return "\n\n".join(out)


# --- ここにコマンドを追加するだけで /ws と /api/cmd から呼べるようになる ---
# 値: 引数なしで str を返す関数。シェル1行なら lambda: subprocess.check_output(...)
# 例) "lmstudio_start": lambda: subprocess.check_output(
#         ["lm-studio", "server", "start"], text=True, timeout=30)
COMMANDS: dict[str, callable] = {
    "status": get_status_text,
    "reboot": do_reboot,
    "shutdown": do_shutdown,
    "vnc_start": do_vnc_start,
    "vnc_stop": do_vnc_stop,
    "vnc_status": do_vnc_status,
    "chrome_start": do_chrome_start,
    "chrome_close": do_chrome_close,
    "screen_off": do_screen_off,
    "screen_on": do_screen_on,
    "display_fix": do_display_fix,
    "display_diag": do_display_diag,
    "screen_diag": do_screen_diag,
    # "lmstudio_start": ...,
    # "lmstudio_stop": ...,
}


def run_command(cmd: str) -> dict:
    """/ws と /api/cmd 共通のコマンド実行。"""
    fn = COMMANDS.get(cmd)
    if fn is None:
        return {"type": "result", "cmd": cmd, "ok": False,
                "message": f"不明なコマンド: {cmd} (利用可: {', '.join(COMMANDS)})"}
    try:
        return {"type": "result", "cmd": cmd, "ok": True, "message": str(fn())}
    except Exception as e:
        return {"type": "result", "cmd": cmd, "ok": False, "message": f"実行エラー: {e}"}


# ---------------------------------------------------------------------------
# HTTP フォールバック (i-FILTER等で WebSocket がブロックされる環境用)
#   POST /api/cmd   : {"cmd": "status"} -> {"cmd":..., "ok":..., "message":...}
#   GET  /api/audio : 24kHz/mono/s16le PCM をチャンク転送でストリーミング
# ---------------------------------------------------------------------------
@app.post("/api/cmd")
async def api_cmd(req: Request):
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"ok": False, "message": "JSONではありません"}, status_code=400)
    return JSONResponse(run_command(str(body.get("cmd", ""))))


@app.get("/api/audio")
async def api_audio():
    try:
        cmd = build_ffmpeg_cmd()
    except Exception as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=500)
    print(f"[/api/audio] ffmpeg 起動: {' '.join(cmd)}", flush=True)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )

    async def gen():
        try:
            assert proc.stdout is not None
            while True:
                data = await proc.stdout.read(CHUNK_BYTES)
                if not data:
                    break
                yield data
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3)
                except asyncio.TimeoutError:
                    proc.kill()
            print("[/api/audio] 終了", flush=True)

    return StreamingResponse(
        gen(), media_type="application/octet-stream",
        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
    )


# ---------------------------------------------------------------------------
# /ws : 遠隔操作 + ハートビート
# ---------------------------------------------------------------------------
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    global _screen_clients
    await ws.accept()
    print("[/ws] 接続", flush=True)
    stop = asyncio.Event()

    async def heartbeat():
        try:
            while not stop.is_set():
                await asyncio.sleep(HEARTBEAT_SEC)
                await ws.send_text(json.dumps({"type": "ping", "ts": time.time()}))
        except Exception:
            pass

    hb = asyncio.create_task(heartbeat())
    stream_task = None
    stream_interval = 0.1

    async def screenshot_stream():
        # サーバープッシュ: キャッシュの最新フレームを送り続ける。
        # 要求→応答の往復 (RTT 250ms) を待たないので、fps は RTT に縛られない。
        # 修正 (2026-12-10 21時): 前回の「同じ絵は送らない」は強すぎた。
        # マウスだけ動かしてもXカーソルはキャプチャに写らず絵が変わらないため、
        # ほぼ全フレームが重複と判定されて送られず、常に1fpsになっていた。
        # 今は重複でも0.2秒以上たっていれば送る (静止時でも5fpsの心拍)。
        # 変わった絵は即送る。カーソル描き込みと合わせればマウス移動でもfpsが上がる。
        # 念のため: キャッシュが1秒以上更新されなければ (ワーカーの
        # クライアント数カウントがずれて止まっていた場合など) 直接1枚取る。
        last_ts = 0.0
        last_send = time.time()
        last_hash = None
        try:
            while True:
                ensure_screen_worker()
                with _screen_lock:
                    data, ts = _screen_cache["data"], _screen_cache["ts"]
                if data and ts > last_ts:
                    last_ts = ts
                    h = hashlib.md5(data).digest()
                    if h == last_hash and time.time() - last_send < 0.2:
                        with _screen_lock:
                            _screen_cache["dup_skipped"] = _screen_cache.get("dup_skipped", 0) + 1
                        await asyncio.sleep(stream_interval)
                        continue
                    last_hash = h
                    last_send = time.time()
                    _t0 = time.monotonic()
                    try:
                        await ws.send_bytes(data)
                    except Exception:
                        break
                    with _screen_lock:
                        _screen_cache["send_ms"] = (time.monotonic() - _t0) * 1000
                        _screen_cache["sent_frames"] = _screen_cache.get("sent_frames", 0) + 1
                elif time.time() - last_send > 1.0:
                    data2, _err, _ms = await asyncio.to_thread(_capture_once)
                    if data2:
                        last_hash = hashlib.md5(data2).digest()
                        last_send = time.time()
                        _t0 = time.monotonic()
                        try:
                            await ws.send_bytes(data2)
                        except Exception:
                            break
                        with _screen_lock:
                            _screen_cache["send_ms"] = (time.monotonic() - _t0) * 1000
                            _screen_cache["sent_frames"] = _screen_cache.get("sent_frames", 0) + 1
                await asyncio.sleep(stream_interval)
        except asyncio.CancelledError:
            pass

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send_text(json.dumps({"type": "error", "message": "JSONではありません"}))
                continue

            if msg.get("type") == "pong":
                continue
            if msg.get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
                continue
            # --- 埋め込み仮想ブラウザ ---
            if msg.get("type") == "screenshot_stream_start":
                try:
                    # キャプチャ1枚が約32msかかるため、60fps (16ms) は物理的に無理。
                    # 16msで要求しても同じ絵の重複送信になるだけなので、33ms (30fps) で下限を切る。
                    # これが実質の上限。メーターが60と出ても見た目が上がらない原因だった。
                    stream_interval = max(0.033, min(1.0, float(msg.get("interval", 0.1))))
                except Exception:
                    stream_interval = 0.1
                with _screen_lock:
                    _screen_cache["hi_fps"] = stream_interval < 0.05
                    _screen_cache["light"] = bool(msg.get("light", False))
                if stream_task is None or stream_task.done():
                    _screen_clients += 1
                    stream_task = asyncio.create_task(screenshot_stream())
                continue
            if msg.get("type") == "screenshot_stream_stop":
                if stream_task is not None:
                    stream_task.cancel()
                    stream_task = None
                    _screen_clients = max(0, _screen_clients - 1)
                continue
            if msg.get("type") == "screenshot":
                ensure_screen_worker()
                with _screen_lock:
                    data, ts, err = _screen_cache["data"], _screen_cache["ts"], _screen_cache["error"]
                if data and time.time() - ts < 5:
                    # バイナリで送る (base64より33%軽い)。フロントは Blob として受ける。
                    await ws.send_bytes(data)
                else:
                    # ストリームが止まっていてキャッシュが古いときは1枚だけ取る
                    data2, err2, _ms = await asyncio.to_thread(_capture_once)
                    if data2:
                        await ws.send_bytes(data2)
                    else:
                        await ws.send_text(json.dumps({"type": "screenshot_error", "message": err2 or err or "画面を取得中です。"}))
                continue
            if msg.get("type") == "mouse":
                try:
                    x, y = int(msg.get("x", 0)), int(msg.get("y", 0))
                    _mouse_pos[0], _mouse_pos[1] = x, y
                    btn = int(msg.get("button", 1))
                    e = await asyncio.to_thread(_xdotool, "mousemove", str(x), str(y), "click", str(btn))
                    if e:
                        await ws.send_text(json.dumps({"type": "error", "message": e}))
                except Exception as e:
                    await ws.send_text(json.dumps({"type": "error", "message": f"マウス失敗: {e}"}))
                continue
            if msg.get("type") == "mousemove":
                # 直前の移動がまだ処理中なら捨てる。古い位置を送っても遅れるだけ。
                if not _input_lock.acquire(blocking=False):
                    continue
                try:
                    x, y = int(msg.get("x", 0)), int(msg.get("y", 0))
                    _mouse_pos[0], _mouse_pos[1] = x, y
                    e = await asyncio.to_thread(_xdotool, "mousemove", str(x), str(y))
                    # 移動のタイムアウトはログにだけ残し、画面のログ欄を汚さない
                    if e:
                        print(f"[input] mousemove 失敗: {e}", flush=True)
                except Exception as e:
                    print(f"[input] mousemove 失敗: {e}", flush=True)
                finally:
                    _input_lock.release()
                continue
            if msg.get("type") in ("mousedown", "mouseup"):
                try:
                    x, y = int(msg.get("x", 0)), int(msg.get("y", 0))
                    _mouse_pos[0], _mouse_pos[1] = x, y
                    btn = int(msg.get("button", 1))
                    act = "mousedown" if msg.get("type") == "mousedown" else "mouseup"
                    e = await asyncio.to_thread(_xdotool, "mousemove", str(x), str(y), act, str(btn))
                    if e:
                        await ws.send_text(json.dumps({"type": "error", "message": e}))
                except Exception as e:
                    await ws.send_text(json.dumps({"type": "error", "message": f"マウス失敗: {e}"}))
                continue
            if msg.get("type") == "key":
                k = str(msg.get("key", ""))
                mapping = {"Enter": "Return", "Backspace": "BackSpace", " ": "space", "Tab": "Tab",
                           "Escape": "Escape", "Delete": "Delete", "Home": "Home", "End": "End",
                           "PageUp": "Page_Up", "PageDown": "Page_Down", "Insert": "Insert",
                           "ArrowUp": "Up", "ArrowDown": "Down", "ArrowLeft": "Left", "ArrowRight": "Right",
                           "F1": "F1", "F2": "F2", "F3": "F3", "F4": "F4", "F5": "F5", "F6": "F6",
                           "F7": "F7", "F8": "F8", "F9": "F9", "F10": "F10", "F11": "F11", "F12": "F12"}
                k = mapping.get(k, k)
                mods = []
                if msg.get("ctrl"): mods.append("ctrl")
                if msg.get("alt"): mods.append("alt")
                if msg.get("shift"): mods.append("shift")
                if msg.get("meta"): mods.append("super")
                if mods and len(k) > 1 or (mods and k == "space"):
                    combo = "+".join(mods + [k])
                    e = await asyncio.to_thread(_xdotool, "key", combo)
                elif mods and len(k) == 1:
                    combo = "+".join(mods + [k])
                    e = await asyncio.to_thread(_xdotool, "key", combo)
                elif len(k) == 1:
                    e = await asyncio.to_thread(_xdotool, "type", "--", k)
                else:
                    e = await asyncio.to_thread(_xdotool, "key", k)
                if e:
                    await ws.send_text(json.dumps({"type": "error", "message": e}))
                continue
            if msg.get("type") == "scroll":
                # 修正前はマウス位置を送らず1回だけ click 4/5 していたため、
                # カーソルがスクロール対象の上にないと効かなかった。
                # 今はカーソル位置へ移動してから、量に応じた回数だけ1回の xdotool で送る。
                try:
                    dy = int(msg.get("dy", 0))
                    steps = max(1, min(8, int(msg.get("steps", 1))))
                    x, y = int(msg.get("x", 960)), int(msg.get("y", 540))
                    btn = "4" if dy < 0 else "5"
                    if not _input_lock.acquire(blocking=False):
                        continue
                    try:
                        e = await asyncio.to_thread(
                            _xdotool, "mousemove", str(x), str(y),
                            "click", "--repeat", str(steps), "--delay", "15", btn)
                        if e:
                            print(f"[input] scroll 失敗: {e}", flush=True)
                    finally:
                        _input_lock.release()
                except Exception as e:
                    await ws.send_text(json.dumps({"type": "error", "message": f"スクロール失敗: {e}"}))
                continue
            if msg.get("type") == "paste_text":
                out = await asyncio.to_thread(do_paste_text, str(msg.get("text", "")))
                await ws.send_text(json.dumps({"type": "result", "cmd": "paste_text", "ok": True, "message": out}))
                continue
            if msg.get("type") == "open_url":
                out = await asyncio.to_thread(do_browser_open_url, str(msg.get("url", "")))
                await ws.send_text(json.dumps({"type": "result", "cmd": "open_url", "ok": True, "message": out}))
                continue

            cmd = msg.get("cmd", "")
            fn = COMMANDS.get(cmd)
            if fn is None:
                await ws.send_text(json.dumps({
                    "type": "result", "cmd": cmd,
                    "ok": False,
                    "message": f"不明なコマンド: {cmd} (利用可: {', '.join(COMMANDS)})",
                }))
                continue
            try:
                out = await asyncio.to_thread(fn)
                await ws.send_text(json.dumps({
                    "type": "result", "cmd": cmd, "ok": True, "message": str(out),
                }))
            except Exception as e:
                await ws.send_text(json.dumps({
                    "type": "result", "cmd": cmd, "ok": False, "message": f"実行エラー: {e}",
                }))
    except WebSocketDisconnect:
        print("[/ws] 切断", flush=True)
    finally:
        stop.set()
        hb.cancel()
        if stream_task is not None:
            stream_task.cancel()
            _screen_clients = max(0, _screen_clients - 1)


# ---------------------------------------------------------------------------
# /audio : ffmpeg でシステム音声をキャプチャして PCM で流す
# ---------------------------------------------------------------------------
def build_ffmpeg_cmd() -> list[str]:
    if platform.system() == "Windows":
        if not AUDIO_DEVICE:
            raise RuntimeError(
                "AUDIO_DEVICE が未設定です。.env に DirectShow デバイス名を設定してください。"
                "(確認: ffmpeg -list_devices true -f dshow -i dummy)"
            )
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "dshow", "-i", f"audio={AUDIO_DEVICE}",
            "-ar", "24000", "-ac", "1", "-f", "s16le", "-",
        ]
    # Ubuntu (PulseAudio / PipeWire): 既定シンクの .monitor から取る
    sink = subprocess.check_output(
        ["pactl", "get-default-sink"], text=True, timeout=5,
    ).strip()
    monitor = f"{sink}.monitor"
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "pulse", "-i", monitor,
        "-ar", "24000", "-ac", "1", "-f", "s16le", "-",
    ]


@app.websocket("/audio")
async def audio_endpoint(ws: WebSocket):
    await ws.accept()
    print("[/audio] 接続", flush=True)
    try:
        cmd = build_ffmpeg_cmd()
    except Exception as e:
        await ws.send_text(json.dumps({"type": "error", "message": str(e)}))
        await ws.close()
        return

    print(f"[/audio] ffmpeg 起動: {' '.join(cmd)}", flush=True)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    send_lock = asyncio.Lock()
    stop = asyncio.Event()

    async def drain():
        # クライアントからの pong 等を読み捨てる。読まないと受信キューに溜まり、
        # 切断を検知できない。テキスト ping は送らない (PCM 自体がキープアライブ)。
        try:
            while not stop.is_set():
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
        except Exception:
            pass
        finally:
            stop.set()

    async def log_stderr():
        assert proc.stderr is not None
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            print(f"[ffmpeg] {line.decode(errors='ignore').rstrip()}", flush=True)

    drain_task = asyncio.create_task(drain())
    log_task = asyncio.create_task(log_stderr())
    try:
        assert proc.stdout is not None
        while not stop.is_set():
            data = await proc.stdout.read(CHUNK_BYTES)
            if not data:
                print(f"[/audio] ffmpeg 出力が終わりました (returncode={proc.returncode})", flush=True)
                break
            async with send_lock:
                await ws.send_bytes(data)
    except WebSocketDisconnect:
        print("[/audio] 切断", flush=True)
    except Exception as e:
        print(f"[/audio] エラー: {e}", flush=True)
    finally:
        stop.set()
        drain_task.cancel()
        log_task.cancel()
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                proc.kill()
        try:
            await ws.close()
        except Exception:
            pass


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=PORT, log_level="info")
