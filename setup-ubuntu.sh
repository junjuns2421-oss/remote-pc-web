#!/usr/bin/env bash
# Ubuntu メインPC用ワンコマンド・セットアップ (このリポジトリの直下で実行)
#   bash setup-ubuntu.sh
# 途中で GITHUB_TOKEN / GIST_ID を聞くので、事前に Secret Gist と Fine-grained PAT を用意しておくこと。
set -e
cd "$(dirname "$0")"

echo "== 1. 依存パッケージ =="
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip ffmpeg pulseaudio-utils curl

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "== cloudflared を導入 =="
  curl -L -o /tmp/cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  sudo dpkg -i /tmp/cloudflared.deb
fi

echo "== 2. Python 環境 =="
python3 -m venv venv || true
./venv/bin/pip install -q -r requirements.txt

echo "== 3. .env =="
if [ ! -f .env ]; then
  cp .env.example .env
  echo "GITHUB_TOKEN と GIST_ID を入力してください (空欄なら後で .env を直接編集できます)"
  read -rp "GITHUB_TOKEN: " tok
  read -rp "GIST_ID: " gid
  [ -n "$tok" ] && sed -i "s|^GITHUB_TOKEN=.*|GITHUB_TOKEN=$tok|" .env
  [ -n "$gid" ] && sed -i "s|^GIST_ID=.*|GIST_ID=$gid|" .env
else
  echo ".env は既にあります (変更しません)"
fi

echo "== 4. sudoers (reboot/shutdown用) =="
if [ ! -f /etc/sudoers.d/remote-pc ]; then
  echo "$USER ALL=(ALL) NOPASSWD: /sbin/shutdown" | sudo tee /etc/sudoers.d/remote-pc >/dev/null
  sudo chmod 440 /etc/sudoers.d/remote-pc
  sudo visudo -c
else
  echo "sudoers は既に設定済みです"
fi

echo "== 完了: サーバーを起動します =="
echo "停止は Ctrl+C。バックグラウンドで動かす場合は nohup ./venv/bin/python server.py & を使ってください。"
./venv/bin/python server.py
