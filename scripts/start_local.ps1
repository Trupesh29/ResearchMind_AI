# ResearchMind AI - Single-Command Local Application Launcher
param (
    [string]$HostAddress = "127.0.0.1",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$BackendOnly,
    [switch]$FrontendOnly,
    [ValidateSet("single-thread", "custom")]
    [string]$CpuProfile = "single-thread",
    [ValidateSet("cache_first", "offline", "online")]
    [string]$ModelAssetMode = "cache_first",
    [string]$LogDir = (Join-Path $PSScriptRoot "..\logs")
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path

$prevOpenBlas = [Environment]::GetEnvironmentVariable("OPENBLAS_NUM_THREADS", "Process")
$prevOmp = [Environment]::GetEnvironmentVariable("OMP_NUM_THREADS", "Process")
$prevHost = [Environment]::GetEnvironmentVariable("HOST", "Process")
$prevAssetMode = [Environment]::GetEnvironmentVariable("MODEL_ASSET_MODE", "Process")
$prevHfOffline = [Environment]::GetEnvironmentVariable("HF_HUB_OFFLINE", "Process")
$prevTrOffline = [Environment]::GetEnvironmentVariable("TRANSFORMERS_OFFLINE", "Process")
$prevIoEncoding = [Environment]::GetEnvironmentVariable("PYTHONIOENCODING", "Process")
$prevBackendUrl = [Environment]::GetEnvironmentVariable("VITE_BACKEND_URL", "Process")
$exitCode = 0

function Get-DescendantProcessIds([int]$TargetPid) {
    $result = @()
    try {
        if ($IsWindows -or $env:OS -like "*Windows*") {
            $processes = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
            $pending = @($TargetPid)
            while ($pending.Count -gt 0) {
                $parentPid = [int]$pending[0]
                $pending = @($pending | Select-Object -Skip 1)
                $children = @($processes | Where-Object { [int]$_.ParentProcessId -eq $parentPid })
                foreach ($child in $children) {
                    $childPid = [int]$child.ProcessId
                    if ($result -notcontains $childPid -and $pending -notcontains $childPid) {
                        $result += $childPid
                        $pending += $childPid
                    }
                }
            }
        } else {
            $children = @(& ps -o pid= --ppid $TargetPid 2>$null)
            foreach ($child in $children) {
                $childPid = [int]($child.Trim())
                if ($childPid -gt 0) {
                    $result += Get-DescendantProcessIds -TargetPid $childPid
                    $result += $childPid
                }
            }
        }
    } catch {}
    return @($result | Select-Object -Unique)
}

function Stop-DescendantProcesses([int]$TargetPid) {
    try {
        if ($IsWindows -or $env:OS -like "*Windows*") {
            $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $TargetPid" -ErrorAction SilentlyContinue
            foreach ($child in $children) {
                Stop-DescendantProcesses -TargetPid $child.ProcessId
            }
        } else {
            $children = (& ps -o pid= --ppid $TargetPid 2>$null)
            foreach ($child in $children) {
                $childPid = [int]($child.Trim())
                if ($childPid -gt 0) {
                    Stop-DescendantProcesses -TargetPid $childPid
                }
            }
        }
    } catch {}
    Stop-Process -Id $TargetPid -Force -ErrorAction SilentlyContinue
}

function Test-ProcessRunning([int]$TargetPid) {
    try {
        $process = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        return ($null -ne $process -and -not $process.HasExited)
    } catch {
        return $false
    }
}

function Stop-OwnedProcessTree([int]$RootPid, [int[]]$TrackedPids) {
    $processIds = @($TrackedPids + $RootPid | Where-Object { $_ -gt 0 } | Select-Object -Unique)
    $failed = $false
    foreach ($processId in $processIds) {
        if (-not (Test-ProcessRunning $processId)) { continue }
        try {
            if ($IsWindows -or $env:OS -like "*Windows*") {
                & taskkill.exe /PID $processId /T /F 2>$null | Out-Null
                $taskkillExitCode = $LASTEXITCODE
                if ($taskkillExitCode -ne 0) {
                    Write-Warning "Cleanup taskkill failed for PID ${processId} with exit code $taskkillExitCode."
                    $failed = $true
                }
            } else {
                Stop-DescendantProcesses -TargetPid $processId
            }
        } catch {
            Write-Warning "Cleanup failed for PID ${processId}: $($_.Exception.Message)"
            $failed = $true
        }
    }

    $deadline = (Get-Date).AddSeconds(3)
    do {
        $remaining = @($processIds | Where-Object { Test-ProcessRunning $_ })
        if ($remaining.Count -eq 0) { break }
        Start-Sleep -Milliseconds 100
    } while ((Get-Date) -lt $deadline)
    if ($remaining.Count -gt 0) {
        Write-Warning "Cleanup did not stop all owned process IDs: $($remaining -join ', ')."
        $failed = $true
    }
    return $failed
}

# The servers run in hidden windows, so their output goes to log files. Each start replaces the last log.
function Start-LoggedPython([string]$Name, [string[]]$Arguments) {
    $log = Join-Path $LogDir "$Name-$BackendPort"
    $process = Start-Process -FilePath $pythonExe -ArgumentList $Arguments `
        -WorkingDirectory $ProjectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$log.log" -RedirectStandardError "$log.err.log"
    $null = $process.Handle # without this, Windows PowerShell reports no ExitCode for redirected processes
    return $process
}

function Test-PortAvailable ([string]$Address, [int]$Port) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $connect = $tcp.BeginConnect($Address, $Port, $null, $null)
        $success = $connect.AsyncWaitHandle.WaitOne(200, $false)
        if ($success) {
            $tcp.EndConnect($connect)
            return $false # port is occupied
        }
        return $true # port is available
    } catch {
        return $true
    } finally {
        $tcp.Close()
    }
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "          ResearchMind AI — Six-Week Local MVP Launch        " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

Push-Location $ProjectRoot
$backendProc = $null
$frontendProc = $null
$workerProc = $null
$backendTreePids = @()
$frontendTreePids = @()

try {
    if ($BackendPort -le 0 -or $BackendPort -gt 65535) {
        throw "Invalid BackendPort ${BackendPort}: port must be between 1 and 65535."
    }
    if ($FrontendPort -le 0 -or $FrontendPort -gt 65535) {
        throw "Invalid FrontendPort ${FrontendPort}: port must be between 1 and 65535."
    }
    if (-not $BackendOnly -and -not $FrontendOnly -and $BackendPort -eq $FrontendPort) {
        throw "BackendPort and FrontendPort must be different (both were $BackendPort)."
    }

    if ($FrontendOnly -and -not (Test-PortAvailable $HostAddress $FrontendPort)) {
        throw "Port $FrontendPort is already in use on $HostAddress."
    }
    if ($BackendOnly -and -not (Test-PortAvailable $HostAddress $BackendPort)) {
        throw "Port $BackendPort is already in use on $HostAddress."
    }
    if (-not $BackendOnly -and -not $FrontendOnly) {
        if (-not (Test-PortAvailable $HostAddress $BackendPort)) {
            throw "Backend port $BackendPort is already in use on $HostAddress."
        }
        if (-not (Test-PortAvailable $HostAddress $FrontendPort)) {
            throw "Frontend port $FrontendPort is already in use on $HostAddress."
        }
    }

    $pythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    $uvicornExe = Join-Path $ProjectRoot ".venv\Scripts\uvicorn.exe"
    if (-not $FrontendOnly) {
        if (-not (Test-Path $pythonExe)) {
            Write-Error "Virtual environment not found at .venv. Run scripts/setup_dev.ps1 first."
            exit 1
        }

        # Apply CPU runtime profile and model-asset mode before starting backend/worker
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
        Write-Host "Runtime Profile: CpuProfile=$CpuProfile (OPENBLAS_NUM_THREADS=$($env:OPENBLAS_NUM_THREADS), OMP_NUM_THREADS=$($env:OMP_NUM_THREADS)), MODEL_ASSET_MODE=$($env:MODEL_ASSET_MODE)" -ForegroundColor DarkCyan

        # Verify Database Migrations
        Write-Host "[1/3] Verifying SQLite database and migrations..." -ForegroundColor Yellow
        & $pythonExe -m alembic -c backend/alembic.ini upgrade head

        if ($LASTEXITCODE -ne 0) {
            Write-Error "Database migration check failed."
            exit 1
        }
        Write-Host "Database is up to date at latest migration head." -ForegroundColor Green
    }

    # Processing jobs require the standalone worker as well as the HTTP API.
    if (-not $FrontendOnly) {
        New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
        $LogDir = (Resolve-Path $LogDir).Path
        $env:PYTHONIOENCODING = "utf-8"
        Write-Host "Server and worker logs: $LogDir" -ForegroundColor DarkCyan
        # The backend refuses to run without a login on a network address, and reads that address from HOST.
        $env:HOST = $HostAddress
        $workerProc = Start-LoggedPython "worker" @("-m", "worker.main")
        Start-Sleep -Milliseconds 800
        if ($workerProc.HasExited) { throw "Processing worker failed to start. See the logs in $LogDir." }
    }

    # Launch Servers
    if ($FrontendOnly) {
        if (-not (Test-PortAvailable $HostAddress $FrontendPort)) {
            Write-Error "Port $FrontendPort is already in use on $HostAddress."
            exit 1
        }
        Write-Host "[2/2] Launching Frontend only on http://${HostAddress}:${FrontendPort}..." -ForegroundColor Cyan
        Set-Location (Join-Path $ProjectRoot "frontend")
        npm run dev -- --host $HostAddress --port $FrontendPort
        $exitCode = if ($LASTEXITCODE) { $LASTEXITCODE } else { 0 }
    } elseif ($BackendOnly) {
        if (-not (Test-PortAvailable $HostAddress $BackendPort)) {
            Write-Error "Port $BackendPort is already in use on $HostAddress."
            exit 1
        }
        Write-Host "[2/2] Launching Backend only on http://${HostAddress}:${BackendPort}..." -ForegroundColor Cyan
        $backendProc = Start-LoggedPython "backend" @("-m", "uvicorn", "backend.app.main:app", "--host", $HostAddress, "--port", "$BackendPort", "--reload")

        Start-Sleep -Milliseconds 800
        if ($backendProc.HasExited) {
            Write-Error "Backend process failed to start (exit code $($backendProc.ExitCode)). See the logs in $LogDir."
            exit 1
        }

        while (-not $backendProc.HasExited -and -not $workerProc.HasExited) {
            Start-Sleep -Milliseconds 500
        }
        if ($backendProc.HasExited -and $backendProc.ExitCode -ne 0) {
            $exitCode = $backendProc.ExitCode
        } elseif ($workerProc.HasExited -and $workerProc.ExitCode -ne 0) {
            $exitCode = $workerProc.ExitCode
        } elseif ($backendProc.HasExited -or $workerProc.HasExited) {
            $exitCode = 1
        }
    } else {
        Write-Host "[2/3] Starting FastAPI Backend on http://${HostAddress}:${BackendPort}..." -ForegroundColor Green
        $backendProc = Start-LoggedPython "backend" @("-m", "uvicorn", "backend.app.main:app", "--host", $HostAddress, "--port", "$BackendPort")

        Start-Sleep -Milliseconds 800
        if ($backendProc.HasExited) {
            Write-Error "Backend process failed to start (exit code $($backendProc.ExitCode)). See the logs in $LogDir."
            exit 1
        }

        Write-Host "[3/3] Starting Vite Frontend on http://${HostAddress}:${FrontendPort}..." -ForegroundColor Green
        $frontendDir = Join-Path $ProjectRoot "frontend"
        $npmCmd = if ($IsWindows -or $env:OS -like "*Windows*") { "npm.cmd" } else { "npm" }
        $env:VITE_BACKEND_URL = "http://${HostAddress}:$BackendPort"
        $frontendProc = Start-Process -FilePath $npmCmd `
            -ArgumentList "run", "dev", "--", "--host", $HostAddress, "--port", "$FrontendPort" `
            -WorkingDirectory $frontendDir `
            -WindowStyle Hidden -PassThru

        Write-Host ""
        Write-Host "Both servers are running concurrently:" -ForegroundColor Cyan
        Write-Host "  Backend API: http://${HostAddress}:${BackendPort}" -ForegroundColor Cyan
        Write-Host "  Frontend UI:  http://${HostAddress}:${FrontendPort}" -ForegroundColor Cyan
        Write-Host "Press Ctrl+C to stop both servers (or close this window)." -ForegroundColor Yellow

        # Monitor loop
        while (-not $backendProc.HasExited -and -not $frontendProc.HasExited -and -not $workerProc.HasExited) {
            Start-Sleep -Milliseconds 500
        }
        if ($backendProc.HasExited -and $backendProc.ExitCode -ne 0) {
            $exitCode = $backendProc.ExitCode
        } elseif ($frontendProc.HasExited -and $frontendProc.ExitCode -ne 0) {
            $exitCode = $frontendProc.ExitCode
        } elseif ($workerProc.HasExited -and $workerProc.ExitCode -ne 0) {
            $exitCode = $workerProc.ExitCode
        } elseif ($backendProc.HasExited -or $frontendProc.HasExited -or $workerProc.HasExited) {
            $exitCode = 1
        }
    }
} finally {
    if ($backendProc -and $backendProc.HasExited -and $backendProc.ExitCode -ne 0 -and $exitCode -eq 0) {
        $exitCode = $backendProc.ExitCode
    }
    if ($frontendProc -and $frontendProc.HasExited -and $frontendProc.ExitCode -ne 0 -and $exitCode -eq 0) {
        $exitCode = $frontendProc.ExitCode
    }
    if ($workerProc -and $workerProc.HasExited -and $workerProc.ExitCode -ne 0 -and $exitCode -eq 0) {
        $exitCode = $workerProc.ExitCode
    }
    Write-Host "`nStopping server processes..." -ForegroundColor Yellow
    # 1. Attempt graceful exit if possible
    if ($backendProc -and -not $backendProc.HasExited) {
        try {
            $backendProc.CloseMainWindow() | Out-Null
            $backendProc.WaitForExit(1000) | Out-Null
        } catch {}
    }
    if ($frontendProc -and -not $frontendProc.HasExited) {
        try {
            $frontendProc.CloseMainWindow() | Out-Null
            $frontendProc.WaitForExit(1000) | Out-Null
        } catch {}
    }

    # Snapshot descendants before forced cleanup; wrappers can exit during the graceful wait.
    if ($backendProc) {
        $backendTreePids += Get-DescendantProcessIds -TargetPid $backendProc.Id
        $backendTreePids = @($backendTreePids | Select-Object -Unique)
    }
    if ($frontendProc) {
        $frontendTreePids += Get-DescendantProcessIds -TargetPid $frontendProc.Id
        $frontendTreePids = @($frontendTreePids | Select-Object -Unique)
    }

    # 2. Bounded forced process-tree cleanup
    $cleanupFailed = $false
    if ($workerProc) {
        $cleanupFailed = (Stop-OwnedProcessTree -RootPid $workerProc.Id -TrackedPids @()) -or $cleanupFailed
    }
    if ($backendProc) {
        $cleanupFailed = (Stop-OwnedProcessTree -RootPid $backendProc.Id -TrackedPids $backendTreePids) -or $cleanupFailed
    }
    if ($frontendProc) {
        $cleanupFailed = (Stop-OwnedProcessTree -RootPid $frontendProc.Id -TrackedPids $frontendTreePids) -or $cleanupFailed
    }
    if ($cleanupFailed -and $exitCode -eq 0) {
        $exitCode = 1
    }
    [Environment]::SetEnvironmentVariable("OPENBLAS_NUM_THREADS", $prevOpenBlas, "Process")
    [Environment]::SetEnvironmentVariable("OMP_NUM_THREADS", $prevOmp, "Process")
    [Environment]::SetEnvironmentVariable("HOST", $prevHost, "Process")
    [Environment]::SetEnvironmentVariable("MODEL_ASSET_MODE", $prevAssetMode, "Process")
    [Environment]::SetEnvironmentVariable("HF_HUB_OFFLINE", $prevHfOffline, "Process")
    [Environment]::SetEnvironmentVariable("TRANSFORMERS_OFFLINE", $prevTrOffline, "Process")
    [Environment]::SetEnvironmentVariable("PYTHONIOENCODING", $prevIoEncoding, "Process")
    [Environment]::SetEnvironmentVariable("VITE_BACKEND_URL", $prevBackendUrl, "Process")
    Pop-Location
}
exit $exitCode
