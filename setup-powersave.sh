#!/usr/bin/env bash
# 画面OFF・省電力で動かすための設定 — Ubuntu メインPCで1回だけ実行
#   bash setup-powersave.sh
# やること:
#   - 画面が消えても PC がスリープ / サスペンドしないようにする (画面OFFはOK、停止はNG)
#   - 画面ブランクは5分後にして、ロックはしない (リモート操作が止まらないように)
#   - フタを閉じても、電源ボタンを押してもサスペンドしない
#   - 画面OFFはモニターの電源ボタンが一番確実。設定だけでは画面は消えない点に注意。
set -e
cd "$(dirname "$0")"

echo "== 1. GNOME の電源設定 (画面は消える、PCは止まらない) =="
# 放置してもサスペンドしない (AC・バッテリーとも)
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing' || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-timeout 0 || true
gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-timeout 0 || true
gsettings set org.gnome.settings-daemon.plugins.power idle-dim false || true
gsettings set org.gnome.settings-daemon.plugins.power ambient-enabled false || true
# 画面ブランクは5分後 (画面は消えるが、システムは動いたまま)
gsettings set org.gnome.desktop.session idle-delay 300 || true
# スクリーンセーバーのロックはしない (画面OFFで操作が止まらないように)
gsettings set org.gnome.desktop.screensaver lock-enabled false || true
gsettings set org.gnome.desktop.screensaver idle-activation-enabled false || true
gsettings set org.gnome.desktop.screensaver lock-delay 0 || true

echo "== 2. systemd のスリープ / サスペンドを無効化 =="
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target || true

echo "== 3. フタ・電源ボタンを押してもサスペンドしない =="
sudo mkdir -p /etc/systemd/logind.conf.d
cat <<'EOF' | sudo tee /etc/systemd/logind.conf.d/remote-pc.conf >/dev/null
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandlePowerKey=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
EOF
sudo systemctl restart systemd-logind || true

echo "== 4. CPU・GPU を省電力モードに =="
# power-profiles-daemon があれば power-saver にする (Ubuntu 24.04 標準)
powerprofilesctl set power-saver 2>/dev/null || sudo apt install -y power-profiles-daemon 2>/dev/null && powerprofilesctl set power-saver 2>/dev/null || true
# CPU ガバナーを powersave にする (AMD P-State / intel_pstate 両対応を試みる)
for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
  echo powersave | sudo tee "$f" >/dev/null 2>&1 || true
done
# AMD GPU (Radeon 780M 等) を低電力に: DPM を battery / low にする
for f in /sys/class/drm/card*/device/power_dpm_state; do
  echo battery | sudo tee "$f" >/dev/null 2>&1 || true
done
for f in /sys/class/drm/card*/device/power_dpm_force_performance_level; do
  echo low | sudo tee "$f" >/dev/null 2>&1 || true
done
# powertop の自動チューニング (あれば)
sudo powertop --auto-tune 2>/dev/null || sudo apt install -y powertop 2>/dev/null && sudo powertop --auto-tune 2>/dev/null || true
echo "  現在のプロファイル: $(powerprofilesctl get 2>/dev/null || echo 不明)"
echo "  CPU ガバナー: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo 不明)"

echo "== 5. DPMS (画面の省電力) を有効化 =="
# X セッションの場合のみ。Wayland ではモニターの電源ボタンを使うこと。
if [ -n "$DISPLAY" ]; then
  xset dpms 300 300 300 2>/dev/null || true
  xset s 300 2>/dev/null || true
fi

echo ""
echo "== 確認 =="
gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type || true
gsettings get org.gnome.desktop.session idle-delay || true
systemctl is-enabled sleep.target suspend.target hibernate.target hybrid-sleep.target 2>&1 || true
echo ""
echo "== 画面を消す方法 =="
echo "  一番確実なのはモニター本体の電源ボタンです。PCは動いたままです。"
echo "  自動で消す場合は、5分放置すると画面がブランクになります (上記設定)。"
echo "  すぐ消したい場合は、メインPCで次のどちらかを実行してください:"
echo "    xset dpms force off          # X セッションの場合"
echo "    bash screen-off.sh           # このリポジトリのスクリプト (X/Wayland両対応を試みる)"
echo ""
echo "== 完了 =="
echo "再起動後もこの設定は残ります。サーバー・VNC・Funnel の自動起動は"
echo "bash setup-autostart.sh で別途設定できます。"
