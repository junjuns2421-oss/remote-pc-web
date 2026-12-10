#!/usr/bin/env bash
# 仮想ブラウザ (:2 XFCE) で日本語入力 (fcitx5 + Mozc) を使えるようにする。
# 使い方: bash setup-ime.sh
# 実行後、VNC を再起動する (vnc_stop -> vnc_start)。
# 仮想ブラウザの Chrome で Ctrl+Space で日本語ON/OFF、Ctrl+Shift で切り替え。
set -e
sudo apt update
sudo apt install -y fcitx5 fcitx5-mozc fcitx5-config-qt im-config xclip
im-config -n fcitx5 || true
mkdir -p ~/.config/fcitx5
cat > ~/.config/fcitx5/profile <<'EOF'
[Groups/0]
Name=Default
Default Layout=us
DefaultIM=mozc
[Groups/0/Items/0]
Name=keyboard-us
Layout=us
[Groups/0/Items/1]
Name=mozc
Layout=jp
[GroupOrder]
0=Default
EOF
# VNC :2 の起動時に fcitx5 を自動起動させる
if [ -f ~/.vnc/xstartup ]; then
  grep -q fcitx5 ~/.vnc/xstartup || cat >> ~/.vnc/xstartup <<'EOF'
export GTK_IM_MODULE=fcitx
export QT_IM_MODULE=fcitx
export XMODIFIERS=@im=fcitx
fcitx5 -d &
EOF
fi
echo "日本語入力の設定が終わりました。VNC を再起動してください (vnc_stop -> vnc_start)。"
echo "仮想ブラウザで Ctrl+Space で日本語ON/OFFです。"
