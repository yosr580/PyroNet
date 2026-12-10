# PyroNet: starts the PC side, each part in its own window.
#   1. Watchtower (PyroNet-software/node/node.py)  - THE app: map, alerts, field system, technician controls
#                                                    http://<this PC>:8000/   (phones on the same Wi-Fi too)
#   2. Vision service (fire CNN on the camera images, over MQTT)
#   3. (-Sim)     ESP32 simulator, when no board is connected
#   4. (-NodeRed) optional Node-RED dashboard on :1880/dashboard (not needed: the Watchtower shows everything)
# MQTT broker: the Mosquitto service on port 1883.
#
#   powershell -ExecutionPolicy Bypass -File run_pyronet.ps1           real boards
#   powershell -ExecutionPolicy Bypass -File run_pyronet.ps1 -Sim      simulator instead of the boards
#   add -Fresh to start the Watchtower with no old alerts or fires
param([switch]$Sim, [switch]$NodeRed, [switch]$Fresh)

$main = $PSScriptRoot
$soft = Join-Path (Split-Path $main -Parent) "PyroNet-software"

$mq = Get-Service mosquitto -ErrorAction SilentlyContinue
if ($mq -and $mq.Status -ne 'Running') { Start-Service mosquitto }
if (-not $mq) { Write-Host "No Mosquitto service: install it (mosquitto.org) or start Node-RED with -NodeRed and enable its Aedes broker node." -ForegroundColor Yellow }

$fresh = if ($Fresh) { " --fresh" } else { "" }
Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$host.UI.RawUI.WindowTitle='PyroNet Watchtower'; cd '$soft'; python -u node/node.py --mqtt 127.0.0.1:1883 --map 1=N07$fresh"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$host.UI.RawUI.WindowTitle='PyroNet vision'; cd '$main\pc'; python -u -m pyronet_pc.vision_mqtt"
if ($NodeRed) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$host.UI.RawUI.WindowTitle='PyroNet Node-RED'; node-red -u '$main\nodered'"
}
if ($Sim) {
    Start-Sleep 6
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$host.UI.RawUI.WindowTitle='PyroNet ESP32 simulator'; cd '$main'; python -u tools/central_sim.py"
}

$ips = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
       Select-Object -ExpandProperty IPAddress
Write-Host ""
Write-Host "PyroNet PC side started." -ForegroundColor Green
Write-Host "  Watchtower: http://localhost:8000/   (phones: http://$($ips[0]):8000/)"
Write-Host "    technician  nour.a / nour2026  -> Field system page: sensors, camera, central node, all controls"
Write-Host "    response    sami.b / sami2026  -> map, alerts, fires; Field system read-only (+ wake camera, silence buzzer)"
if ($NodeRed) { Write-Host "  Node-RED  : http://localhost:1880/dashboard (optional)" }
if ($ips -match '^192\.168\.4\.') {
    Write-Host "  On PyroNet-NET: the central node finds this broker by itself (port 1883)." -ForegroundColor Green
} else {
    Write-Host "  Not on PyroNet-NET: either join it, or set the central node's uplink + MQTT host ($($ips[0])) on http://192.168.4.1/net" -ForegroundColor Yellow
}
