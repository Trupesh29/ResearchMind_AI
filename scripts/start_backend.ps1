# ResearchMind AI - Backend Development Server Launcher
param (
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8000,
    [ValidateSet("single-thread", "custom")]
    [string]$CpuProfile = "single-thread",
    [ValidateSet("cache_first", "offline", "online")]
    [string]$ModelAssetMode = "cache_first"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path

$prevOpenBlas = [Environment]::GetEnvironmentVariable("OPENBLAS_NUM_THREADS", "Process")
$prevOmp = [Environment]::GetEnvironmentVariable("OMP_NUM_THREADS", "Process")
$prevHost = [Environment]::GetEnvironmentVariable("HOST", "Process")
$prevAssetMode = [Environment]::GetEnvironmentVariable("MODEL_ASSET_MODE", "Process")
$prevHfOffline = [Environment]::GetEnvironmentVariable("HF_HUB_OFFLINE", "Process")
$prevTrOffline = [Environment]::GetEnvironmentVariable("TRANSFORMERS_OFFLINE", "Process")

Push-Location $ProjectRoot
try {
    $uvicornExe = Join-Path $ProjectRoot ".venv\Scripts\uvicorn.exe"
    if (-not (Test-Path $uvicornExe)) {
        Write-Error "Virtual environment not found at .venv. Please run powershell -File scripts/setup_dev.ps1 first."
        exit 1
    }

    if ($CpuProfile -eq "single-thread") {
        if (-not $env:OPENBLAS_NUM_THREADS) { $env:OPENBLAS_NUM_THREADS = "1" }
        if (-not $env:OMP_NUM_THREADS) { $env:OMP_NUM_THREADS = "1" }
    }
    if ($PSBoundParameters.ContainsKey("ModelAssetMode") -or -not $env:MODEL_ASSET_MODE) {
        $env:MODEL_ASSET_MODE = $ModelAssetMode
    }
    if ($env:MODEL_ASSET_MODE -eq "offline") {
        if (-not $env:HF_HUB_OFFLINE) { $env:HF_HUB_OFFLINE = "1" }
        if (-not $env:TRANSFORMERS_OFFLINE) { $env:TRANSFORMERS_OFFLINE = "1" }
    } elseif ($env:MODEL_ASSET_MODE -eq "online") {
        [Environment]::SetEnvironmentVariable("HF_HUB_OFFLINE", $null, "Process")
        [Environment]::SetEnvironmentVariable("TRANSFORMERS_OFFLINE", $null, "Process")
    }

    Write-Host "Starting ResearchMind AI FastAPI Backend on http://${HostAddress}:${Port}..." -ForegroundColor Cyan
    Write-Host "Runtime Profile: CpuProfile=$CpuProfile (OPENBLAS_NUM_THREADS=$($env:OPENBLAS_NUM_THREADS), OMP_NUM_THREADS=$($env:OMP_NUM_THREADS)), MODEL_ASSET_MODE=$($env:MODEL_ASSET_MODE)" -ForegroundColor DarkCyan
    # The backend refuses to run without a login on a network address, and reads that address from HOST.
    $env:HOST = $HostAddress
    & $uvicornExe backend.app.main:app --host $HostAddress --port $Port --reload
} finally {
    [Environment]::SetEnvironmentVariable("OPENBLAS_NUM_THREADS", $prevOpenBlas, "Process")
    [Environment]::SetEnvironmentVariable("OMP_NUM_THREADS", $prevOmp, "Process")
    [Environment]::SetEnvironmentVariable("HOST", $prevHost, "Process")
    [Environment]::SetEnvironmentVariable("MODEL_ASSET_MODE", $prevAssetMode, "Process")
    [Environment]::SetEnvironmentVariable("HF_HUB_OFFLINE", $prevHfOffline, "Process")
    [Environment]::SetEnvironmentVariable("TRANSFORMERS_OFFLINE", $prevTrOffline, "Process")
    Pop-Location
}
