#!/usr/bin/env bash
# 再起動後も自動で動くようにする — Ubuntu メインPCで1回だけ実行
#   bash setup-autostart.sh
# 作るもの (systemd):
#   - remote-pc-web.service (user): server.py を自動起動・常駐 (失敗したら再起動)
#   - remote-pc-vnc.service (user): VNC :2 + websockify を自動起動
#   - remote-pc-funnel.service (system): Tailscale Funnel 8000番 + /vnc を自動起動
# 画面がなくても (ヘッドレスでも) 動く。止めるときは systemctl --user stop / sudo systemctl stop で止める。
set -e
cd "$(dirname "$0")"
REPO="$PWD"
USER_NAME="$USER"
HOME_DIR="$HOME"

echo "== 1. server.py の自動起動 (user service) =="
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/remote-pc-web.service <<EOF
[Unit]
Description=Remote PC Web server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$REPO
ExecStart=$REPO/venv/bin/python $REPO/server.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF

echo "== 2. VNC :2 の自動起動 (user service) =="
cat > ~/.config/systemd/user/remote-pc-vnc.service <<EOF
[Unit]
Description=Remote PC VNC :2
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash $HOME_DIR/start-vnc.sh
RemainAfterExit=yes

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable remote-pc-web.service remote-pc-vnc.service || true
systemctl --user start remote-pc-vnc.service || true
systemctl --user start remote-pc-web.service || true
# linger を有効にしないと、ログアウト後に user service が止まる
sudo loginctl enable-linger "$USER_NAME" || true

echo "== 3. Tailscale Funnel の自動起動 (system service) =="
cat <<EOF | sudo tee /etc/systemd/system/remote-pc-funnel.service >/dev/null
[Unit]
Description=Remote PC Tailscale Funnel
After=network-online.target tailscaled.service
Wants=network-online.target tailscaled.service

[Service]
Type=oneshot
ExecStart=/usr/bin/tailscale funnel --bg 8000
ExecStart=/usr/bin/tailscale funnel --bg --set-path=/vnc http://127.0.0.1:6080
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable remote-pc-funnel.service || true
sudo systemctl start remote-pc-funnel.service || true

echo ""
echo "== 状態 =="
systemctl --user status remote-pc-web.service --no-pager -l | head -20 || true
systemctl --user status remote-pc-vnc.service --no-pager -l | head -10 || true
tailscale funnel status || true
echo ""
echo "== 完了 =="
echo "再起動後も server.py / VNC / Funnel が自動で起動します。"
echo "止めるとき: systemctl --user stop remote-pc-web.service"
echo "          sudo systemctl stop remote-pc-funnel.service"
