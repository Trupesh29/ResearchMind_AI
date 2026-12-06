# ResearchMind AI - Single-shot Browser Verification Runner
# Starts backend and frontend, executes acceptance tests in Google Chrome,
# and cleans up ONLY the processes created by this invocation.

[CmdletBinding()]
param(
    [switch]$Attach,
    [switch]$RequirePhase2,
    [switch]$RequirePhase4,
    [switch]$RequirePhase5,
    [switch]$RequireWeek6,
    [string]$BackendCommand = "",
    [string]$FrontendCommand = "",
    [string]$RunnerCommand = "",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [int]$TimeoutSeconds = 15,
    [string]$ChromePath = "C:\Program Files\Google\Chrome\Application\chrome.exe",
    [int]$SearchDelayMs = 0,
    [ValidateSet("single-thread", "custom")]
    [string]$CpuProfile = "single-thread",
    [ValidateSet("cache_first", "offline", "online")]
    [string]$ModelAssetMode = "offline"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path "$PSScriptRoot\..").Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$UvicornExe = Join-Path $ProjectRoot ".venv\Scripts\uvicorn.exe"
$ScraplingPython = "F:\dev\apps\scrapling\Scripts\python.exe"

if (-not (Test-Path $ScraplingPython)) {
    $ScraplingPython = $PythonExe
}

function Test-PortListening([int]$port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if ($null -ne $conn) {
            return $true
        }
    } catch {}

    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect("127.0.0.1", $port, $null, $null)
        $wait = $async.AsyncWaitHandle.WaitOne(400, $false)
        if ($wait -and $client.Connected) {
            $client.EndConnect($async)
            $client.Close()
            return $true
        }
        $client.Close()
    } catch {}

    return $false
}

function Stop-OwnedProcessTree([int]$targetPid) {
    if (-not $targetPid -or $targetPid -le 0) { return }

    # 1. Kill process tree using Windows taskkill
    try {
        & taskkill.exe /PID $targetPid /T /F 2>$null | Out-Null
    } catch {}

    # 2. Defensive check for any lingering descendant processes if process still exists
    try {
        $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
        if ($null -ne $proc -and -not $proc.HasExited) {
            $children = Get-CimInstance Win32_Process -Filter "ParentProcessId = $targetPid" -OperationTimeoutSec 2 -ErrorAction SilentlyContinue
            if ($children) {
                foreach ($child in $children) {
                    Stop-OwnedProcessTree -targetPid $child.ProcessId
                }
            }
            Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
        }
    } catch {}
}

$backendProc = $null
$frontendProc = $null
$envModified = $false
$prevBackendUrl = [Environment]::GetEnvironmentVariable("VITE_BACKEND_URL", "Process")
$prevDataDir = [Environment]::GetEnvironmentVariable("DATA_DIR", "Process")
$prevDatabaseUrl = [Environment]::GetEnvironmentVariable("DATABASE_URL", "Process")
$prevDisposable = [Environment]::GetEnvironmentVariable("DISPOSABLE_TEST_ENV", "Process")
$prevOpenBlas = [Environment]::GetEnvironmentVariable("OPENBLAS_NUM_THREADS", "Process")
$prevOmp = [Environment]::GetEnvironmentVariable("OMP_NUM_THREADS", "Process")
$prevAssetMode = [Environment]::GetEnvironmentVariable("MODEL_ASSET_MODE", "Process")
$prevHfOffline = [Environment]::GetEnvironmentVariable("HF_HUB_OFFLINE", "Process")
$prevTrOffline = [Environment]::GetEnvironmentVariable("TRANSFORMERS_OFFLINE", "Process")
$runtimeEnvModified = $false
$tempDataDir = $null
$exitCode = 1

try {
    if ($RunnerCommand -and $RequireWeek6) {
        throw "-RunnerCommand cannot establish Week 6 acceptance. Use the built-in browser runner when -RequireWeek6 is specified."
    }

    if ($CpuProfile -eq "single-thread") {
        if (-not $env:OPENBLAS_NUM_THREADS) { $env:OPENBLAS_NUM_THREADS = "1" }
        if (-not $env:OMP_NUM_THREADS) { $env:OMP_NUM_THREADS = "1" }
        $runtimeEnvModified = $true
    }
    if ($PSBoundParameters.ContainsKey("ModelAssetMode") -or -not $env:MODEL_ASSET_MODE) {
        $env:MODEL_ASSET_MODE = $ModelAssetMode
        $runtimeEnvModified = $true
    }
    if ($env:MODEL_ASSET_MODE -eq "offline") {
        if (-not $env:HF_HUB_OFFLINE) { $env:HF_HUB_OFFLINE = "1" }
        if (-not $env:TRANSFORMERS_OFFLINE) { $env:TRANSFORMERS_OFFLINE = "1" }
        $runtimeEnvModified = $true
    }
    if ($env:MODEL_ASSET_MODE -eq "online") {
        [Environment]::SetEnvironmentVariable("HF_HUB_OFFLINE", $null, "Process")
        [Environment]::SetEnvironmentVariable("TRANSFORMERS_OFFLINE", $null, "Process")
        $runtimeEnvModified = $true
    }
    if ($Attach) {
        Write-Host "Attach mode: verifying existing servers on ports $BackendPort and $FrontendPort..." -ForegroundColor Cyan
        if (-not (Test-PortListening $BackendPort)) {
            throw "Attach mode failed: No process is listening on port $BackendPort."
        }
        if (-not (Test-PortListening $FrontendPort)) {
            throw "Attach mode failed: No process is listening on port $FrontendPort."
        }
        if ($RequirePhase2 -or $RequirePhase4 -or $RequirePhase5 -or $RequireWeek6) {
            try {
                $publicConfig = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/config/public" -TimeoutSec 3 -ErrorAction Stop
                if ($publicConfig.disposable_test_env -ne $true) {
                    throw "Target backend on port $BackendPort does not have disposable_test_env enabled. Refusing to run mutating Phase 2/4/5 tests against non-disposable target."
                }
                if (-not $publicConfig.database_identity) {
                    throw "Target backend on port $BackendPort did not return database_identity. Refusing mutating tests."
                }
                if (-not $env:DATABASE_URL) {
                    throw "Local DATABASE_URL environment variable is not set. Attach mode cannot bind local workers/mutations to backend database."
                }
                if ($env:DISPOSABLE_TEST_ENV -ne "1" -and $env:DISPOSABLE_TEST_ENV -ne "true") {
                    throw "Local DISPOSABLE_TEST_ENV is not set to 1 or true. Refusing mutating operations."
                }
                $localDbUrl = $env:DATABASE_URL.Trim()
                if ($localDbUrl.StartsWith("sqlite:///")) {
                    $subPath = $localDbUrl.Substring(10)
                    if (-not $subPath.StartsWith(":memory:")) {
                        $resolved = [System.IO.Path]::GetFullPath($subPath).Replace('\', '/').ToLowerInvariant()
                        $localDbUrl = "sqlite:///$resolved"
                    }
                }
                $hasher = [System.Security.Cryptography.SHA256]::Create()
                $bytes = [System.Text.Encoding]::UTF8.GetBytes($localDbUrl)
                $hashBytes = $hasher.ComputeHash($bytes)
                $localIdentity = [System.BitConverter]::ToString($hashBytes).Replace("-", "").ToLowerInvariant()
                if ($localIdentity -ne $publicConfig.database_identity) {
                    throw "Local DATABASE_URL does not match target backend's database_identity ($localIdentity vs $($publicConfig.database_identity)). Aborting to protect local data."
                }
            } catch {
                throw "Attach mode rejected for Phase 2/4 verification: backend at port $BackendPort is not running in a verified disposable test environment ($($_.Exception.Message))."
            }
        }
    } else {
        if ($BackendPort -le 0 -or $BackendPort -gt 65535) {
            throw "Invalid BackendPort ${BackendPort}: port must be between 1 and 65535."
        }
        if ($FrontendPort -le 0 -or $FrontendPort -gt 65535) {
            throw "Invalid FrontendPort ${FrontendPort}: port must be between 1 and 65535."
        }

        # Strict port protection: ensure ports are free before starting anything
        if (Test-PortListening $BackendPort) {
            throw "Port $BackendPort is already occupied by a pre-existing server. Aborting to avoid conflicts. Use -Attach to run against running servers."
        }
        if (Test-PortListening $FrontendPort) {
            throw "Port $FrontendPort is already occupied by a pre-existing server. Aborting to avoid conflicts. Use -Attach to run against running servers."
        }

        # Provision disposable isolated database and storage directory for owned verification server
        $tempDataDir = Join-Path $ProjectRoot ".temp\browser_test_$([Guid]::NewGuid().ToString('N'))"
        New-Item -ItemType Directory -Path $tempDataDir -Force | Out-Null
        $disposableDbPath = (Join-Path $tempDataDir "researchmind_test.db").Replace('\', '/')

        $env:DATA_DIR = $tempDataDir
        $env:DATABASE_URL = "sqlite:///$disposableDbPath"
        $env:DISPOSABLE_TEST_ENV = "1"
        $env:VITE_BACKEND_URL = "http://127.0.0.1:$BackendPort"
        $envModified = $true

        if (-not $BackendCommand) {
            Write-Host "Migrating and bootstrapping disposable database at $tempDataDir..." -ForegroundColor Cyan
            $alembicConfig = Join-Path $ProjectRoot "backend\alembic.ini"
            Push-Location $ProjectRoot
            try {
                & $PythonExe -m alembic -c $alembicConfig upgrade head
                if ($LASTEXITCODE -ne 0) {
                    throw "Alembic migrations failed on disposable verification database."
                }
                & $PythonExe -m backend.app.db.bootstrap
                if ($LASTEXITCODE -ne 0) {
                    throw "Database bootstrap failed on disposable verification database."
                }
            } finally {
                Pop-Location
            }
        }

        # 1. Launch Backend
        Write-Host "Starting temporary backend on http://127.0.0.1:$BackendPort..." -ForegroundColor Cyan
        if ($BackendCommand) {
            $backendProc = Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $BackendCommand -WorkingDirectory $ProjectRoot -PassThru -WindowStyle Hidden
        } else {
            $backendProc = Start-Process -FilePath $UvicornExe -ArgumentList "backend.app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort" -WorkingDirectory $ProjectRoot -PassThru -WindowStyle Hidden
        }

        Start-Sleep -Milliseconds 300
        if ($backendProc.HasExited) {
            throw "Backend process exited prematurely with code $($backendProc.ExitCode)."
        }

        # 2. Launch Frontend
        Write-Host "Starting temporary frontend on http://127.0.0.1:$FrontendPort..." -ForegroundColor Cyan
        $frontendDir = Join-Path $ProjectRoot "frontend"
        if ($FrontendCommand) {
            $frontendProc = Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $FrontendCommand -WorkingDirectory $frontendDir -PassThru -WindowStyle Hidden
        } else {
            $frontendProc = Start-Process -FilePath "cmd.exe" -ArgumentList "/c", "npm", "run", "dev", "--", "--host", "127.0.0.1", "--port", "$FrontendPort", "--strictPort" -WorkingDirectory $frontendDir -PassThru -WindowStyle Hidden
        }

        Start-Sleep -Milliseconds 300
        if ($frontendProc.HasExited) {
            throw "Frontend process exited prematurely with code $($frontendProc.ExitCode)."
        }
    }

    # 3. Wait for readiness
    Write-Host "Waiting for servers to become ready (timeout: $TimeoutSeconds s)..." -ForegroundColor Cyan
    $ready = $false
    $maxAttempts = [int]($TimeoutSeconds * 2)
    for ($i = 0; $i -lt $maxAttempts; $i++) {
        Start-Sleep -Milliseconds 500

        if (-not $Attach) {
            if ($backendProc -and $backendProc.HasExited) {
                throw "Backend process crashed during startup with code $($backendProc.ExitCode)."
            }
            if ($frontendProc -and $frontendProc.HasExited) {
                throw "Frontend process crashed during startup with code $($frontendProc.ExitCode)."
            }
        }

        try {
            $backendCheck = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/ready" -TimeoutSec 2 -ErrorAction SilentlyContinue
            $frontendCheck = Invoke-WebRequest -Uri "http://127.0.0.1:$FrontendPort" -UseBasicParsing -TimeoutSec 2 -ErrorAction SilentlyContinue
            if ($backendCheck.status -eq "ready" -and $frontendCheck.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {}
    }

    if (-not $ready) {
        throw "Servers failed to become ready within $TimeoutSeconds seconds."
    }

    # 4. Execute Browser Verification Suite
    Write-Host "Both servers ready. Executing browser verification..." -ForegroundColor Green
    if ($RunnerCommand) {
        Invoke-Expression $RunnerCommand
        $exitCode = $LASTEXITCODE
    } else {
        $p2Args = @()
        if ($RequirePhase2 -or (-not $Attach)) {
            $p2Args += "--require-phase2"
        }
        if ($RequirePhase4 -or (-not $Attach)) {
            $p2Args += "--require-phase4"
        }
        if ($RequirePhase5 -or (-not $Attach)) {
            $p2Args += "--require-phase5"
        }
        if ($RequireWeek6 -or (-not $Attach)) {
            $p2Args += "--require-week6"
        }
        if ($SearchDelayMs -gt 0) {
            $p2Args += "--search-delay-ms"
            $p2Args += $SearchDelayMs.ToString()
        }
        & $ScraplingPython "$ProjectRoot\scripts\run_browser_verification.py" `
            --chrome-path $ChromePath `
            --base-url "http://127.0.0.1:$FrontendPort" `
            --output-dir "$ProjectRoot\artifacts\browser_verification" `
            --summary-path "$ProjectRoot\docs\browser_verification_summary.json" `
            @p2Args
        $exitCode = $LASTEXITCODE
    }
} catch {
    Write-Error $_
    $exitCode = 1
} finally {
    Write-Host "Cleaning up owned processes..." -ForegroundColor Cyan
    if ($backendProc) {
        Stop-OwnedProcessTree -targetPid $backendProc.Id
    }
    if ($frontendProc) {
        Stop-OwnedProcessTree -targetPid $frontendProc.Id
    }

    # Restore previous environment state if modified by this invocation
    if ($envModified) {
        if ($null -ne $prevBackendUrl) {
            $env:VITE_BACKEND_URL = $prevBackendUrl
        } else {
            [Environment]::SetEnvironmentVariable("VITE_BACKEND_URL", $null, "Process")
        }
        if ($null -ne $prevDataDir) {
            $env:DATA_DIR = $prevDataDir
        } else {
            [Environment]::SetEnvironmentVariable("DATA_DIR", $null, "Process")
        }
        if ($null -ne $prevDatabaseUrl) {
            $env:DATABASE_URL = $prevDatabaseUrl
        } else {
            [Environment]::SetEnvironmentVariable("DATABASE_URL", $null, "Process")
        }
        if ($null -ne $prevDisposable) {
            $env:DISPOSABLE_TEST_ENV = $prevDisposable
        } else {
            [Environment]::SetEnvironmentVariable("DISPOSABLE_TEST_ENV", $null, "Process")
        }
    }
    if ($runtimeEnvModified) {
        [Environment]::SetEnvironmentVariable("OPENBLAS_NUM_THREADS", $prevOpenBlas, "Process")
        [Environment]::SetEnvironmentVariable("OMP_NUM_THREADS", $prevOmp, "Process")
        [Environment]::SetEnvironmentVariable("MODEL_ASSET_MODE", $prevAssetMode, "Process")
        [Environment]::SetEnvironmentVariable("HF_HUB_OFFLINE", $prevHfOffline, "Process")
        [Environment]::SetEnvironmentVariable("TRANSFORMERS_OFFLINE", $prevTrOffline, "Process")
    }

    if ($tempDataDir -and (Test-Path -LiteralPath $tempDataDir)) {
        Write-Host "Removing disposable test storage at $tempDataDir..." -ForegroundColor Cyan
        for ($i = 1; $i -le 5; $i++) {
            try {
                Remove-Item -LiteralPath $tempDataDir -Recurse -Force -ErrorAction Stop
                break
            } catch {
                if ($i -lt 5) {
                    Start-Sleep -Milliseconds 300
                }
            }
        }
    }
}

exit $exitCode
