#!/usr/bin/env bash
# 画面をすぐ消す — Ubuntu メインPCで実行 (X / Wayland 両方を試みる)
#   bash screen-off.sh
# モニター本体の電源ボタンが一番確実。スクリプトはソフトウェア側から消す方法。
set -e

# X セッションの場合 (VNC :2 ではなく、本物の画面 :1 を想定)
if [ -n "$DISPLAY" ]; then
  xset dpms force off 2>/dev/null && echo "DPMS off (X) を実行しました" && exit 0
fi

# GNOME Wayland の場合: 全モニターを一時的に無効化する (戻すにはモニターの電源ボタンか再ログイン)
# DisplayConfig の PowerSaveMode を使う。失敗したらモニターの電源ボタンを使うこと。
gdbus call --session --dest org.gnome.Mutter.DisplayConfig \
  --object-path /org/gnome/Mutter/DisplayConfig \
  --method org.gnome.Mutter.DisplayConfig.SetPowerSaveMode 1 2>/dev/null \
  && echo "PowerSaveMode=1 (Wayland) を実行しました" && exit 0

echo "ソフトウェアから画面を消せませんでした。モニター本体の電源ボタンを使ってください。"
exit 1
