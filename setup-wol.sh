#!/bin/bash
# Wake-on-LAN を有効化し、再起動後も有効なままにする。
# 有線: enp6s0, MAC 9c:6b:00:7c:43:cb, IP 192.168.1.13 (2026-12-09 確認)
# Netplan 管理のため nmcli ではなく systemd サービスで ethtool を実行する。
set -e
IFACE="${1:-enp6s0}"
echo "WOL を有効化します: $IFACE"
sudo ethtool -s "$IFACE" wol g
sudo tee /etc/systemd/system/wol.service > /dev/null <<EOF
[Unit]
Description=Enable Wake-on-LAN on $IFACE
After=network.target
[Service]
Type=oneshot
ExecStart=/usr/sbin/ethtool -s $IFACE wol g
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable wol.service
echo "--- 確認 ---"
sudo ethtool "$IFACE" | grep Wake-on
echo "Wake-on: g になっていればOK。BIOSでも Wake on LAN / Resume by PCI-E をONにしてください。"
