#!/usr/bin/env bash
# 画面ON / 画面復旧を Pages のボタンだけで動かすための sudo 許可設定。
# 使い方 (メインPCで1回だけ): bash setup-sudoers.sh
# sudo パスワードを1回聞かれるだけ。その後は Pages からパスワードなしで実行できる。
# 許可するのは画面復旧に必要なコマンドだけで、他の sudo は今まで通りパスワードが必要。
set -e
USER_NAME="${SUDO_USER:-$(whoami)}"
FILE="/etc/sudoers.d/remote-pc-web"
echo "ユーザー $USER_NAME に画面復旧用の sudo 許可を付けます。"
sudo tee "$FILE" > /dev/null <<EOF
# remote-pc-web: 画面ON / 画面復旧用 (Pages のボタンから sudo -n で呼ぶ)
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl restart gdm
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl restart systemd-logind
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl unmask sleep.target suspend.target hibernate.target hybrid-sleep.target
$USER_NAME ALL=(root) NOPASSWD: /usr/bin/rm -f /etc/systemd/logind.conf.d/remote-pc.conf
$USER_NAME ALL=(root) NOPASSWD: /usr/sbin/shutdown -r now
$USER_NAME ALL=(root) NOPASSWD: /usr/sbin/shutdown -h now
EOF
sudo chmod 440 "$FILE"
sudo visudo -c -f "$FILE"
echo "OK。次からは Pages の「画面復旧」「画面ON」がパスワードなしで動くはずです。"
echo "確認: sudo -n systemctl restart gdm （画面が一瞬消えて戻るはず）"
