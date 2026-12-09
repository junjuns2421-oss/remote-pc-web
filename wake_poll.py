#!/usr/bin/env python3
"""Androidタブレット用 WOL 中継 (Termux / Python 標準ライブラリのみ)。
Secret Gist の wake.json を30秒ごとに確認し、{"wake": true} なら
マジックパケットを送って、フラグを false に戻す。
使い方 (Termux):
  pkg install python -y
  python wake_poll.py
  初回は GIST_ID と GITHUB_TOKEN を聞かれる (入力は画面に出ない)。
  終わらせるには Ctrl+C。常駐させるには nohup python wake_poll.py &
"""
import json, os, socket, sys, time, urllib.request

MAC = "9c:6b:00:7c:43:cb"
BROADCAST = "192.168.1.255"
PORT = 9
POLL_SEC = 30

def send_wol(mac):
    b = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    pkt = b"\xff" * 6 + b * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.sendto(pkt, (BROADCAST, PORT))
    s.close()

def gist_get(gist_id, token):
    req = urllib.request.Request(f"https://api.github.com/gists/{gist_id}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)

def gist_set_wake(gist_id, token, wake):
    body = json.dumps({"files": {"wake.json": {"content": json.dumps({"wake": wake})}}}).encode()
    req = urllib.request.Request(f"https://api.github.com/gists/{gist_id}", data=body, method="PATCH",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)

def main():
    gist_id = os.environ.get("GIST_ID") or input("GIST_ID: ").strip()
    import getpass
    token = os.environ.get("GITHUB_TOKEN") or getpass.getpass("GITHUB_TOKEN (画面に出ません): ").strip()
    print(f"WOL中継を開始: MAC={MAC} へ {BROADCAST}:{PORT}、{POLL_SEC}秒ごとに確認", flush=True)
    while True:
        try:
            g = gist_get(gist_id, token)
            content = g.get("files", {}).get("wake.json", {}).get("content", "{}")
            wake = json.loads(content).get("wake") is True
            if wake:
                print("wake=true を検出。マジックパケットを送ります。", flush=True)
                send_wol(MAC)
                gist_set_wake(gist_id, token, False)
                print("送信済み。フラグを false に戻しました。", flush=True)
        except Exception as e:
            print(f"確認失敗: {e}", flush=True)
        time.sleep(POLL_SEC)

if __name__ == "__main__":
    main()
