# Windows 11 メインPC用セットアップ (PowerShell を管理者として実行し、このフォルダで実行)
#   .\setup-windows.ps1
# 事前に Python / ffmpeg / cloudflared を PATH に入れておくこと (README参照)。
# AUDIO_DEVICE は ffmpeg -list_devices true -f dshow -i dummy で確認した名前を使うこと。
Set-Location $PSScriptRoot
$ErrorActionPreference = "Stop"

foreach ($cmd in @("python","ffmpeg","cloudflared")) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "見つかりません: $cmd — README の導入手順を確認してください。" -ForegroundColor Red
    exit 1
  }
}
Write-Host "ffmpeg オーディオデバイス一覧:" -ForegroundColor Cyan
ffmpeg -list_devices true -f dshow -i dummy 2>&1 | Select-String "audio"

if (-not (Test-Path .env)) {
  Copy-Item .env.example .env
  $tok = Read-Host "GITHUB_TOKEN"
  $gid = Read-Host "GIST_ID"
  $dev = Read-Host "AUDIO_DEVICE (例: Stereo Mix (Realtek(R) Audio))"
  $env_text = Get-Content .env -Raw
  if ($tok) { $env_text = $env_text -replace "^GITHUB_TOKEN=.*", "GITHUB_TOKEN=$tok" }
  if ($gid) { $env_text = $env_text -replace "^GIST_ID=.*", "GIST_ID=$gid" }
  if ($dev) { $env_text = $env_text -replace "^AUDIO_DEVICE=.*", "AUDIO_DEVICE=$dev" }
  Set-Content .env $env_text
} else {
  Write-Host ".env は既にあります (変更しません)"
}

if (-not (Test-Path venv)) { python -m venv venv }
.\venv\Scripts\pip install -r requirements.txt
Write-Host "完了: サーバーを起動します (停止は Ctrl+C)" -ForegroundColor Green
.\venv\Scripts\python server.py
