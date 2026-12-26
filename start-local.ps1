param(
    [ValidateRange(1024, 65535)][int]$Port = 8521,
    [switch]$Offline,
    [switch]$Demo
)
$ErrorActionPreference = 'Stop'
$localPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$sharedPython = Join-Path $PSScriptRoot '..\smart-grid-runtime-check\.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $localPython) { $pythonExe = $localPython }
elseif (Test-Path -LiteralPath $sharedPython) { $pythonExe = $sharedPython }
else { $pythonExe = (Get-Command python.exe -ErrorAction Stop).Source }
$previousMode = $env:SMART_GRID_OFFLINE
$previousData = $env:SMART_GRID_DATA_DIR
$previousDemo = $env:SMART_GRID_DEMO
Push-Location -LiteralPath $PSScriptRoot
try {
    if ($Offline) { $env:SMART_GRID_OFFLINE = '1' }
    if ($Demo) {
        $env:SMART_GRID_DEMO = '1'
        $env:SMART_GRID_DATA_DIR = Join-Path $PSScriptRoot 'tmp\demo'
    }
    & $pythonExe -m streamlit run app.py --server.address 127.0.0.1 --server.port $Port --server.headless true
    if ($LASTEXITCODE -ne 0) { throw "Streamlit failed ($LASTEXITCODE)" }
} finally {
    $env:SMART_GRID_OFFLINE = $previousMode
    $env:SMART_GRID_DATA_DIR = $previousData
    $env:SMART_GRID_DEMO = $previousDemo
    Pop-Location
}
