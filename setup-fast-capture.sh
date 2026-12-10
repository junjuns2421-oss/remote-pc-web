#!/usr/bin/env bash
# FPS改善用: 高速キャプチャ (mss + Pillow) を入れる。
# 使い方: bash setup-fast-capture.sh
# その後サーバーを再起動する。
set -e
cd ~/remote-pc-web
./venv/bin/pip install -q mss pillow || pip3 install -q --user mss pillow
./venv/bin/python -c "import mss, PIL; print('mss OK')"
echo "高速キャプチャの準備ができました。サーバーを再起動してください。"
