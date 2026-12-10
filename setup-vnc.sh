#!/usr/bin/env bash
# 仮想ブラウザ (noVNC) 用セットアップ — Ubuntu メインPCで実行
#   bash setup-vnc.sh
# 構成: XFCE + TigerVNC (:2 / 5902) + noVNC/websockify (6080) + Google Chrome
# 公開は Tailscale Funnel の 8443番で行う (メインの 8000番とは別ポート)。
#   sudo tailscale funnel --bg --https=8443 6080
# 接続先: https://<tailnetホスト>:8443/vnc.html
set -e
cd "$(dirname "$0")"

echo "== 1. XFCE + TigerVNC + noVNC を入れる =="
sudo apt update
sudo apt install -y xfce4 xfce4-goodies dbus-x11 \
  tigervnc-standalone-server tigervnc-tools \
  novnc websockify imagemagick xdotool

echo "== 2. Google Chrome を入れる (x86_64用 .deb。snapのChromiumはVNCで動かないため) =="
if ! command -v google-chrome-stable >/dev/null 2>&1; then
  wget -q -O /tmp/google-chrome-stable_current_amd64.deb \
    https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
  sudo apt install -y /tmp/google-chrome-stable_current_amd64.deb
else
  echo "Chrome は既に入っています"
fi

echo "== 3. VNC の設定 (1280x720 / localhostのみ) =="
mkdir -p ~/.vnc
cat > ~/.vnc/config <<'EOF'
session=xfce
geometry=1280x720
depth=24
localhost
alwaysshared
EOF
mkdir -p ~/.chrome-profile

if [ ! -f ~/.vnc/passwd ]; then
  echo "VNCパスワードを設定してください (6〜8文字。noVNCで接続するときに入力します)"
  vncpasswd
else
  echo "VNCパスワードは既にあります (変える場合は vncpasswd を実行)"
fi

echo "== 4. 起動スクリプトを作る =="
cat > ~/start-vnc.sh <<'EOS'
#!/usr/bin/env bash
# VNC :2 + websockify 6080 を起動する。既に動いていればそのまま。
# vncserver が「already running」で失敗しても、websockify まで進むこと (set -e を使わない)。
if ! pgrep -f "Xvnc :2" >/dev/null && ! pgrep -f "Xtigervnc :2" >/dev/null; then
  rm -f /tmp/.X2-lock /tmp/.X11-unix/X2
  vncserver :2 -geometry 1280x720 -depth 24 -localhost || echo "VNC :2 は既に動いています (ロックが残っている場合は vncserver -kill :2 で消してください)"
  sleep 1
  # vncconfig のクリップボード設定ダイアログがデスクトップ左上に出るので消す
  pkill -f vncconfig || true
else
  echo "VNC :2 は既に動いています"
fi
if ! pgrep -f "websockify.*6080" >/dev/null; then
  nohup websockify --web=/usr/share/novnc 127.0.0.1:6080 localhost:5902 > ~/websockify.log 2>&1 &
  echo "websockify を起動しました (6080)"
else
  echo "websockify は既に動いています"
fi
# Chrome をキオスク (全画面) で自動起動する。
# 従来は VNC だけが自動起動で Chrome は手動だったため、PC起動直後は
# XFCE のパネルやデスクトップが見えていた。キオスクなら最初から
# 画面全体がブラウザになり、サーバー再起動後に「ブラウザ起動」を
# 押したときと同じ実質全画面になる。
if ! pgrep -f "chrome-profile-vnc" >/dev/null; then
  (sleep 3
   # 念のため XFCE のトップパネルを自動隠しにする (キオスクがパネルを覆う保険。失敗しても無視)
   DISPLAY=:2 XAUTHORITY="$HOME/.Xauthority" xfconf-query -c xfce4-panel -p /panels/panel-1/autohide -n -t bool -s true >/dev/null 2>&1 || true
   DISPLAY=:2 XAUTHORITY="$HOME/.Xauthority" XDG_SESSION_TYPE=x11 GDK_BACKEND=x11 \
   env -u WAYLAND_DISPLAY /usr/bin/google-chrome-stable --no-sandbox --disable-gpu \
     --ozone-platform=x11 --kiosk --no-first-run --no-default-browser-check \
     --disable-session-crashed-bubble --window-position=0,0 \
     --user-data-dir="$HOME/.chrome-profile-vnc" >/dev/null 2>&1 &) || true
  echo "Chrome をキオスクで自動起動しました"
else
  echo "Chrome は既に動いています"
fi
echo "仮想デスクトップ: http://127.0.0.1:6080/vnc.html"
EOS
chmod +x ~/start-vnc.sh

cat > ~/stop-vnc.sh <<'EOS'
#!/usr/bin/env bash
vncserver -kill :2 || true
pkill -f "websockify.*6080" || true
pkill -f "google-chrome-stable" || true
echo "VNC を止めました"
EOS
chmod +x ~/stop-vnc.sh

echo "== 5. VNC + websockify を起動する =="
bash ~/start-vnc.sh

echo ""
echo "== 次に Funnel (8443番) を起動する =="
echo "  sudo tailscale funnel --bg --https=8443 6080"
echo "  tailscale funnel status"
echo ""
echo "接続先 (Chrome OSから): https://<tailnetホスト>:8443/vnc.html"
echo "  例: https://suzuki-istdei-s2a6-1.tail917e60.ts.net:8443/vnc.html"
echo "VNCパスワードを聞かれたら、3で設定したものを入力してください。"
