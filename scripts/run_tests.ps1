# Run pytest and coverage for all 5 Python microservices inside python:3.12-slim containers.
$ErrorActionPreference = "Continue"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Services = @(
    "user-service",
    "product-service",
    "order-service",
    "payment-service",
    "notification-service",
    "ai-service"
)

$Results = @()
$TotalPassed = 0
$TotalFailed = 0
$TotalCovered = 0
$TotalStatements = 0
$AnyFailure = $false

foreach ($Service in $Services) {
    $ServicePath = Join-Path $RepoRoot "services\$Service"
    Write-Host "`n=== Testing $Service ===" -ForegroundColor Cyan

    $Cmd = "pip install -q -r requirements.txt -r requirements-dev.txt && pytest -q --cov=. --cov-report=term-missing --cov-report=json:coverage.json"
    $OutputLines = docker run --rm `
        -v "${ServicePath}:/app" `
        -v shopsphere-pip-cache:/root/.cache/pip `
        -w /app `
        python:3.12-slim `
        sh -c $Cmd 2>&1

    $ExitCode = $LASTEXITCODE
    $OutputLines | ForEach-Object { Write-Host $_ }
    $OutputText = ($OutputLines | Out-String)

    $Passed = 0
    $Failed = 0
    if ($OutputText -match '(\d+)\s+passed') {
        $Passed = [int]$Matches[1]
    }
    if ($OutputText -match '(\d+)\s+failed') {
        $Failed = [int]$Matches[1]
    }
    if ($OutputText -match '(\d+)\s+errors?') {
        $Failed += [int]$Matches[1]
    }

    if ($ExitCode -ne 0) {
        $AnyFailure = $true
        if ($Failed -eq 0) {
            $Failed = 1
        }
    }

    $Covered = 0
    $Statements = 0
    $Pct = 0.0
    $CovFile = Join-Path $ServicePath "coverage.json"
    if (Test-Path $CovFile) {
        $CovRaw = Get-Content -Raw $CovFile
        if ($CovRaw -match '"totals"\s*:\s*\{([^}]*)\}') {
            $TotalsBlock = $Matches[1]
            if ($TotalsBlock -match '"covered_lines"\s*:\s*(\d+)') { $Covered = [int]$Matches[1] }
            if ($TotalsBlock -match '"num_statements"\s*:\s*(\d+)') { $Statements = [int]$Matches[1] }
            if ($TotalsBlock -match '"percent_covered"\s*:\s*([0-9.]+)') { $Pct = [math]::Round([double]$Matches[1], 1) }
        }
    }

    $TotalPassed += $Passed
    $TotalFailed += $Failed
    $TotalCovered += $Covered
    $TotalStatements += $Statements

    $Results += [PSCustomObject]@{
        Service  = $Service
        Passed   = $Passed
        Failed   = $Failed
        Coverage = "$Pct%"
    }
}

$TotalPct = if ($TotalStatements -gt 0) {
    [math]::Round(($TotalCovered / $TotalStatements) * 100, 1)
} else {
    0.0
}

$Results += [PSCustomObject]@{
    Service  = "TOTAL"
    Passed   = $TotalPassed
    Failed   = $TotalFailed
    Coverage = "$TotalPct%"
}

Write-Host "`n=== Test & Coverage Summary ===" -ForegroundColor Green
$Results | Format-Table -AutoSize

if ($AnyFailure -or $TotalFailed -gt 0) {
    exit 1
}
