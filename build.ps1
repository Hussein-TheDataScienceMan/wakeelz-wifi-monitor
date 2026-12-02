# Builds the Windows app: dist\WakeelzWiFiMonitor\ and dist\WakeelzWiFiMonitor-<version>-win64.zip (+ .sha256).
# Run from the project folder:  powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".venv\Scripts\python.exe"
$version = (& $py -c "import wifimon; print(wifimon.__version__)").Trim()
$name = "WakeelzWiFiMonitor"

& $py -m PyInstaller --noconfirm --clean --windowed --onedir --name $name `
    --icon web\icon.ico --add-data "web;web" `
    --hidden-import pystray._win32 --collect-submodules webview `
    run_app.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$zip = "dist\$name-$version-win64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist\$name" -DestinationPath $zip
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path $zip -Leaf)" | Set-Content -Encoding ascii "$zip.sha256"
Write-Host "Built $zip ($hash)"
